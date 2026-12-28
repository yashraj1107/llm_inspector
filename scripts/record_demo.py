"""
scripts/record_demo.py — Dev-only Playwright script that records a ~25-second
walkthrough of the llm_inspector dashboard seeded by examples/demo.py.

Outputs docs/images/demo.webm (and converts to docs/images/demo.gif under 5 MB
if `ffmpeg` is available on PATH).

Usage:
    python scripts/record_demo.py
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "docs" / "images"
WEBM_PATH = OUT_DIR / "demo.webm"
GIF_PATH = OUT_DIR / "demo.gif"

MAX_GIF_BYTES = 5 * 1024 * 1024

FFMPEG_CMD_TEMPLATE = (
    'ffmpeg -y -i "{webm}" '
    '-vf "fps=10,scale=960:-1:flags=lanczos,split[s0][s1];'
    '[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer" '
    '"{gif}"'
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"Server did not become ready at {url}")


def _resolve_server_python() -> str:
    venv_py = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return str(venv_py)
    unix_venv_py = REPO_ROOT / ".venv" / "bin" / "python"
    if unix_venv_py.exists():
        return str(unix_venv_py)
    return sys.executable


def record_walkthrough() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    server_py = _resolve_server_python()

    with tempfile.TemporaryDirectory(prefix="llm_inspector_rec_", ignore_cleanup_errors=True) as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_file = tmp_path / "demo.db"
        video_dir = tmp_path / "video"
        video_dir.mkdir(parents=True, exist_ok=True)

        subprocess.run(
            [server_py, str(REPO_ROOT / "examples" / "demo.py"), "--db", str(db_file)],
            cwd=str(REPO_ROOT),
            check=True,
        )

        port = _free_port()
        proc = subprocess.Popen(
            [
                server_py,
                "-m",
                "llm_inspector.cli",
                "ui",
                "--db",
                str(db_file),
                "--no-browser",
                "--port",
                str(port),
            ],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        raw_video_path: Path | None = None
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_ready(f"{base_url}/api/stats/cost")

            with sync_playwright() as pw:
                try:
                    browser = pw.chromium.launch(channel="chrome", headless=True)
                except Exception:
                    browser = pw.chromium.launch(headless=True)

                context = browser.new_context(
                    viewport={"width": 1280, "height": 720},
                    record_video_dir=str(video_dir),
                    record_video_size={"width": 1280, "height": 720},
                )
                page = context.new_page()

                # 1. Flat trace list (~4.5s)
                page.goto(base_url, wait_until="networkidle")
                page.wait_for_selector("#list-container .trace-row", timeout=10000)
                page.locator("#list-container .trace-row").first.click()
                page.wait_for_timeout(4000)

                # 2. Failed trace + redacted secret (~5s)
                page.locator("#list-container .trace-row.failed").first.click()
                page.wait_for_timeout(2500)
                page.locator('#detail-tabs .detail-tab[data-tab="RESPONSE / ERROR"]').click()
                page.wait_for_timeout(2500)

                # 3. Switch to Tree View (~4s)
                page.click("#btn-view-toggle")
                page.wait_for_timeout(4000)

                # 4. Open workflow span waterfall Timeline (~5s)
                page.locator("#list-container .trace-row", has_text="customer_support_agent").first.click()
                page.wait_for_selector("#tab-timeline", state="visible", timeout=5000)
                page.click("#tab-timeline")
                page.wait_for_timeout(5000)

                # 5. Replay & Diff walkthrough (~6.5s)
                page.click("#btn-view-toggle")
                page.wait_for_timeout(800)
                page.locator("#list-container .trace-row", has_text="gpt-4o-mini").first.click()
                page.wait_for_timeout(1200)
                page.locator('#detail-tabs .detail-tab[data-tab="REPLAY"]').click()
                page.wait_for_timeout(2000)
                page.locator('#detail-tabs .detail-tab[data-tab="DIFF"]').click()
                page.wait_for_timeout(3500)

                video = page.video
                context.close()
                if video is not None:
                    raw_video_path = Path(video.path())
                browser.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

        if raw_video_path is None or not raw_video_path.exists():
            raise RuntimeError("Playwright did not produce a recorded video file.")

        shutil.copy2(raw_video_path, WEBM_PATH)
        print(f"Saved WebM walkthrough: {WEBM_PATH} ({WEBM_PATH.stat().st_size} bytes)")
        return WEBM_PATH


def _find_ffmpeg() -> str | None:
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    # Fall back to Playwright's bundled ffmpeg if present (for dev machines)
    for base in (
        Path.home() / "AppData" / "Local" / "ms-playwright",
        Path.home() / ".cache" / "ms-playwright",
        Path.home() / "Library" / "Caches" / "ms-playwright",
    ):
        if base.exists():
            for cand in sorted(base.glob("ffmpeg-*/ffmpeg*"), reverse=True):
                if cand.is_file():
                    return str(cand)
    return None


def convert_to_gif(webm_path: Path, gif_path: Path) -> bool:
    ffmpeg_bin = _find_ffmpeg()
    if not ffmpeg_bin:
        print("ffmpeg not found on PATH; skipping GIF conversion.")
        print("Run the following command to generate docs/images/demo.gif (under 5 MB):")
        print("  " + FFMPEG_CMD_TEMPLATE.format(webm="docs/images/demo.webm", gif="docs/images/demo.gif"))
        return False

    for fps, width in [(10, 960), (8, 840), (6, 720)]:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-i",
            str(webm_path),
            "-vf",
            (
                f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];"
                "[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
            ),
            str(gif_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            print(f"ffmpeg GIF conversion failed (exit {res.returncode}); keeping WebM.")
            print("Run the following command with a full ffmpeg build to generate docs/images/demo.gif:")
            print("  " + FFMPEG_CMD_TEMPLATE.format(webm="docs/images/demo.webm", gif="docs/images/demo.gif"))
            if gif_path.exists():
                gif_path.unlink()
            return False
        size = gif_path.stat().st_size
        if size <= MAX_GIF_BYTES:
            print(f"Converted GIF: {gif_path} ({size} bytes)")
            return True

    print(f"WARNING: {gif_path} exceeds {MAX_GIF_BYTES} bytes ({gif_path.stat().st_size} bytes).")
    return True


def main() -> int:
    webm = record_walkthrough()
    convert_to_gif(webm, GIF_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
