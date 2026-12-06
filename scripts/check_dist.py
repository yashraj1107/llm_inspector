"""Validate built wheel and sdist artifacts before publishing."""

from __future__ import annotations

import argparse
import re
import sys
import tarfile
import zipfile
from pathlib import Path

REQUIRED_WHEEL_STATIC = (
    "llm_inspector/__init__.py",
    "llm_inspector/py.typed",
    "llm_inspector/static/index.html",
    "llm_inspector/static/app.js",
    "llm_inspector/static/api.js",
    "llm_inspector/static/diff.js",
    "llm_inspector/static/json-tree.js",
    "llm_inspector/static/replay.js",
    "llm_inspector/static/trace-list.js",
    "llm_inspector/static/style.css",
    "llm_inspector/static/login.js",
    "llm_inspector/static/login.css",
)

FORBIDDEN_WHEEL_PREFIXES = (
    "tests/",
    "benchmarks/",
    "docs/",
    "examples/",
    "scripts/",
    "llm_inspector_data/",
    "dist/",
    ".github/",
)

FORBIDDEN_WHEEL_BASENAMES = {
    "seed_demo.py",
}

FORBIDDEN_DB_SUFFIXES = (".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3")

SECRET_FILE_RE = re.compile(
    r"(^|/)(\.env(\..+)?|.*\.(pem|key|p12|pfx)|id_rsa(\.pub)?|credentials\.json)$",
    re.IGNORECASE,
)


def _strip_sdist_root(member_name: str) -> str:
    parts = member_name.split("/", 1)
    return parts[1] if len(parts) == 2 else member_name


def _is_forbidden_common(rel_path: str) -> str | None:
    low = rel_path.lower()
    if low.endswith(FORBIDDEN_DB_SUFFIXES):
        return f"database file present: {rel_path}"
    base = rel_path.rsplit("/", 1)[-1]
    if base.lower() == ".env.example":
        return None
    if SECRET_FILE_RE.search(rel_path):
        return f"secret/env file present: {rel_path}"
    if "llm_inspector_data/" in low or low == "llm_inspector_data":
        return f"runtime data directory present: {rel_path}"
    return None


def check_wheel(wheel_path: Path) -> list[str]:
    errors: list[str] = []
    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())

    for req in REQUIRED_WHEEL_STATIC:
        if req not in names:
            errors.append(f"[wheel] missing required file: {req}")

    if not any(n.endswith("/licenses/LICENSE") or n == "LICENSE" for n in names):
        errors.append("[wheel] missing LICENSE file")

    for name in sorted(names):
        reason = _is_forbidden_common(name)
        if reason:
            errors.append(f"[wheel] {reason}")
        for pref in FORBIDDEN_WHEEL_PREFIXES:
            if name.startswith(pref):
                errors.append(f"[wheel] forbidden top-level path {pref}: {name}")
        base = name.rsplit("/", 1)[-1]
        if base in FORBIDDEN_WHEEL_BASENAMES:
            errors.append(f"[wheel] forbidden script included: {name}")

    return errors


def check_sdist(sdist_path: Path) -> list[str]:
    errors: list[str] = []
    rel_files: set[str] = set()
    with tarfile.open(sdist_path, "r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = _strip_sdist_root(member.name)
            rel_files.add(rel)
            reason = _is_forbidden_common(rel)
            if reason:
                errors.append(f"[sdist] {reason}")

    for req in ("LICENSE", "README.md", *REQUIRED_WHEEL_STATIC):
        if req not in rel_files:
            errors.append(f"[sdist] missing required file: {req}")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify built wheel and sdist contents.")
    parser.add_argument(
        "dist_dir",
        nargs="?",
        default="dist",
        help="Directory containing built .whl and .tar.gz artifacts (default: dist)",
    )
    args = parser.parse_args()

    dist_dir = Path(args.dist_dir)
    if not dist_dir.is_dir():
        print(f"ERROR: dist directory does not exist: {dist_dir}", file=sys.stderr)
        return 1

    wheels = sorted(dist_dir.glob("*.whl"))
    sdists = sorted(dist_dir.glob("*.tar.gz"))

    if not wheels:
        print(f"ERROR: no .whl file found in {dist_dir}", file=sys.stderr)
        return 1
    if not sdists:
        print(f"ERROR: no .tar.gz sdist found in {dist_dir}", file=sys.stderr)
        return 1

    all_errors: list[str] = []
    for whl in wheels:
        all_errors.extend(check_wheel(whl))
    for sdist in sdists:
        all_errors.extend(check_sdist(sdist))

    if all_errors:
        print("check_dist FAILED:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"check_dist PASSED: verified {len(wheels)} wheel(s) and {len(sdists)} sdist(s) in {dist_dir}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
