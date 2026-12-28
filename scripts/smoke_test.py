"""Clean-install wheel smoke test for llm_inspector (runs outside the repo)."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _venv_bin(venv_dir: Path, name: str) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / f"{name}.exe"
    return venv_dir / "bin" / name


def _http_get(url: str) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=3.0) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def _wait_for_server(base_url: str, proc: subprocess.Popen, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"UI server exited prematurely with code {proc.returncode}")
        try:
            status, _ = _http_get(f"{base_url}/api/stats/cost")
            if status == 200:
                return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.25)
    raise RuntimeError(f"UI server did not become ready within {timeout}s (last error: {last_err})")


def run_smoke_test(wheel_path: Path) -> None:
    wheel_path = wheel_path.resolve()
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Wheel not found: {wheel_path}")

    with tempfile.TemporaryDirectory(prefix="llm_inspector_smoke_") as tmp_root:
        root = Path(tmp_root)
        venv_dir = root / "venv"
        workdir = root / "workdir"
        workdir.mkdir(parents=True, exist_ok=True)

        # Create clean venv outside the repository and install built wheel
        subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
        v_python = _venv_bin(venv_dir, "python")
        v_cli = _venv_bin(venv_dir, "llm-inspector")

        subprocess.run(
            [str(v_python), "-m", "pip", "install", "--quiet", str(wheel_path)],
            check=True,
        )

        clean_env = dict(os.environ)
        clean_env.pop("PYTHONPATH", None)
        clean_env.pop("LLM_INSPECTOR_DB_PATH", None)
        clean_env.pop("LLM_INSPECTOR_CLI_DB_PATH", None)
        clean_env.pop("LLM_INSPECTOR_TOKEN", None)

        # (1) 3-line quickstart using a stubbed/mocked SDK call (no API keys required)
        quickstart_py = workdir / "quickstart_smoke.py"
        quickstart_py.write_text(
            """
import sys, types

fake_resp = types.SimpleNamespace(
    choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="Smoke OK", tool_calls=None, function_call=None))],
    usage=types.SimpleNamespace(prompt_tokens=11, completion_tokens=4),
)
openai_pkg = types.ModuleType("openai")
res_pkg = types.ModuleType("openai.resources")
chat_pkg = types.ModuleType("openai.resources.chat")
comp_mod = types.ModuleType("openai.resources.chat.completions")

class Completions:
    def __init__(self):
        self._client = types.SimpleNamespace(base_url="https://api.openai.com/v1")
    def create(self, *args, **kwargs):
        return fake_resp

class AsyncCompletions:
    async def create(self, *args, **kwargs):
        return fake_resp

comp_mod.Completions = Completions
comp_mod.AsyncCompletions = AsyncCompletions
sys.modules["openai"] = openai_pkg
sys.modules["openai.resources"] = res_pkg
sys.modules["openai.resources.chat"] = chat_pkg
sys.modules["openai.resources.chat.completions"] = comp_mod

import llm_inspector
llm_inspector.auto()

resp = comp_mod.Completions().create(
    model="gpt-4o-mini",
    messages=[{"role": "user", "content": "Hello smoke test"}],
)
assert resp.choices[0].message.content == "Smoke OK"
""",
            encoding="utf-8",
        )
        res1 = subprocess.run(
            [str(v_python), str(quickstart_py)],
            cwd=str(workdir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert res1.returncode == 0, f"Quickstart failed:\n{res1.stderr}\n{res1.stdout}"
        print("[1/4] Quickstart + atexit flush passed.")

        # (2) CLI `list` and `show --last`
        cli_cmd_prefix = [str(v_python), "-m", "llm_inspector.cli"]
        if v_cli.exists():
            try:
                subprocess.run(
                    [str(v_cli), "--help"],
                    cwd=str(workdir),
                    env=clean_env,
                    capture_output=True,
                    check=True,
                    timeout=10,
                )
                cli_cmd_prefix = [str(v_cli)]
            except OSError as exc:
                if getattr(exc, "winerror", None) != 4551:
                    raise
                print("  [note] Windows App Control blocked generated llm-inspector.exe; falling back to python -m llm_inspector.cli")

        res_list = subprocess.run(
            [*cli_cmd_prefix, "list"],
            cwd=str(workdir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res_list.returncode == 0, f"CLI list failed:\n{res_list.stderr}"
        assert "gpt-4o-mini" in res_list.stdout, f"Unexpected list output:\n{res_list.stdout}"

        res_show = subprocess.run(
            [*cli_cmd_prefix, "show", "--last"],
            cwd=str(workdir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res_show.returncode == 0, f"CLI show --last failed:\n{res_show.stderr}"
        assert "Smoke OK" in res_show.stdout, f"Unexpected show output:\n{res_show.stdout}"
        print("[2/4] CLI `list` and `show --last` passed.")

        # (3) `llm-inspector ui --no-browser --port <free port>` + HTTP checks
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        ui_proc = subprocess.Popen(
            [*cli_cmd_prefix, "ui", "--no-browser", "--port", str(port)],
            cwd=str(workdir),
            env=clean_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_for_server(base_url, ui_proc, timeout=15.0)

            s_root, b_root = _http_get(f"{base_url}/")
            assert s_root == 200 and "llm_inspector" in b_root

            s_js, b_js = _http_get(f"{base_url}/static/app.js")
            assert s_js == 200 and "fetchCostStats" in b_js

            s_cost, b_cost = _http_get(f"{base_url}/api/stats/cost")
            assert s_cost == 200
            cost_json = json.loads(b_cost)
            assert set(cost_json.keys()) == {"today", "week", "all"}
        finally:
            ui_proc.terminate()
            try:
                ui_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                ui_proc.kill()
                ui_proc.wait(timeout=5)
        print("[3/4] Dashboard UI startup, static assets, and API checks passed.")

        # (4) Non-loopback `--host 0.0.0.0` without token must refuse to start
        port2 = _free_port()
        res_nonlocal = subprocess.run(
            [*cli_cmd_prefix, "ui", "--no-browser", "--host", "0.0.0.0", "--port", str(port2)],
            cwd=str(workdir),
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res_nonlocal.returncode != 0, "Expected non-loopback bind without token to fail"
        assert "Refusing to bind" in res_nonlocal.stderr
        print("[4/4] Non-loopback refusal without token passed.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean-venv wheel smoke test.")
    parser.add_argument(
        "wheel",
        nargs="?",
        default=None,
        help="Path to built .whl file (or use --dist-dir).",
    )
    parser.add_argument(
        "--dist-dir",
        default="dist",
        help="Directory containing the built .whl if positional wheel is omitted (default: dist).",
    )
    args = parser.parse_args()

    if args.wheel:
        wheel_path = Path(args.wheel)
    else:
        wheels = sorted(Path(args.dist_dir).glob("*.whl"))
        if not wheels:
            print(f"ERROR: no .whl found in {args.dist_dir}", file=sys.stderr)
            return 1
        wheel_path = wheels[0]

    run_smoke_test(wheel_path)
    print("smoke_test PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
