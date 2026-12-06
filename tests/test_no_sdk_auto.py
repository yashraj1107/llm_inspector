"""Verify importing and initializing llm_inspector works with zero provider SDKs installed."""

import os
import subprocess
import sys
from pathlib import Path


def test_import_and_auto_work_with_no_provider_sdks(tmp_path: Path):
    repo_root = Path(__file__).resolve().parent.parent
    script = tmp_path / "no_sdk_auto.py"
    script.write_text(
        """
import importlib.abc
import sys

BLOCKED = {"openai", "anthropic", "cohere", "google", "boto3", "botocore"}

class BlockProviderSDKs(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        top = fullname.split(".")[0]
        if top in BLOCKED:
            raise ImportError(f"Simulated missing optional SDK: {fullname}")
        return None

sys.meta_path.insert(0, BlockProviderSDKs())

import llm_inspector
llm_inspector.auto()
assert llm_inspector.stats() == {"queued": 0, "dropped": 0, "written": 0}
llm_inspector.flush(timeout=1.0)
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root)
    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, f"stderr: {result.stderr}\nstdout: {result.stdout}"
