"""Tests for flush_worker, atexit registration, and llm_inspector.flush (Task 2)."""

import atexit
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

import llm_inspector
from llm_inspector import queue_worker


def test_flush_exported_in_init():
    assert hasattr(llm_inspector, "flush")
    assert "flush" in llm_inspector.__all__
    assert callable(llm_inspector.flush)


def test_atexit_registered_only_once(monkeypatch):
    calls = []

    def fake_register(fn, *args, **kwargs):
        calls.append(fn)
        return fn

    monkeypatch.setattr(atexit, "register", fake_register)
    monkeypatch.setattr(queue_worker, "_atexit_registered", False)
    # Prevent spawning a real thread against global DB in this unit check
    fake_thread = mock.MagicMock()
    fake_thread.is_alive.return_value = True
    monkeypatch.setattr(queue_worker, "_worker_thread", fake_thread)

    llm_inspector.auto()
    llm_inspector.auto()
    llm_inspector.start_worker()

    assert calls == [queue_worker.flush_worker]


def test_flush_safe_when_worker_not_started_and_db_unavailable(monkeypatch, capsys):
    # Ensure queue has an event and worker is not running
    monkeypatch.setattr(queue_worker, "_worker_thread", None)
    test_queue = queue_worker.queue.Queue(maxsize=10)
    test_queue.put({"id": "evt-1", "status": "ok"})
    monkeypatch.setattr(queue_worker, "_event_queue", test_queue)
    monkeypatch.setattr(
        queue_worker,
        "get_connection",
        mock.MagicMock(side_effect=sqlite3.OperationalError("disk full")),
    )

    # Should log a warning and NOT raise
    queue_worker.flush_worker(timeout=1.0)
    captured = capsys.readouterr()
    assert "flush_worker failed" in captured.err


def test_subprocess_exit_flushes_mocked_llm_call(tmp_path: Path):
    repo_root = Path(__file__).resolve().parent.parent
    script = tmp_path / "quick_exit.py"
    script.write_text(
        """
import unittest.mock as mock
import llm_inspector

llm_inspector.auto()

mock_client = mock.MagicMock()
mock_client.converse.return_value = {
    "output": {"message": {"content": [{"type": "text", "text": "flushed ok"}]}},
    "usage": {"inputTokens": 7, "outputTokens": 3},
}

wrapped = llm_inspector.wrap_bedrock(mock_client)
wrapped.converse(
    modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
    messages=[{"role": "user", "content": [{"type": "text", "text": "hello"}]}],
)
# Exit immediately with zero sleep and no explicit flush() call!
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
    assert result.returncode == 0, f"stderr: {result.stderr}"

    db_file = tmp_path / "llm_inspector_data" / "traces.db"
    assert db_file.exists(), "traces.db was not created on exit"

    conn = sqlite3.connect(str(db_file))
    try:
        rows = conn.execute(
            "SELECT provider, model, status, response_json FROM traces"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    assert rows[0][0] == "bedrock"
    assert rows[0][1] == "anthropic.claude-3-5-sonnet-20241022-v2:0"
    assert rows[0][2] == "ok"
    assert "flushed ok" in rows[0][3]


def test_explicit_flush_persists_immediately(tmp_path: Path):
    repo_root = Path(__file__).resolve().parent.parent
    script = tmp_path / "explicit_flush.py"
    script.write_text(
        """
import sqlite3
import unittest.mock as mock
import llm_inspector

llm_inspector.auto()

mock_client = mock.MagicMock()
mock_client.converse.return_value = {
    "output": {"message": {"content": [{"type": "text", "text": "immediate"}]}},
    "usage": {"inputTokens": 4, "outputTokens": 2},
}

wrapped = llm_inspector.wrap_bedrock(mock_client)
wrapped.converse(
    modelId="test-model",
    messages=[{"role": "user", "content": [{"type": "text", "text": "ping"}]}],
)

llm_inspector.flush(timeout=3.0)

conn = sqlite3.connect(str(llm_inspector.db_path()))
count = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
conn.close()
assert count == 1, f"Expected 1 row right after flush(), got {count}"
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
    assert result.returncode == 0, f"stderr: {result.stderr}"
