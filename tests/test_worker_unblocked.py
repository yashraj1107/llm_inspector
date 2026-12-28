"""Tests for non-blocking webhook dispatch and worker hook throttling (Task 4)."""

import http.server
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import uuid
from pathlib import Path

from llm_inspector import anomalies, budgets, queue_worker, retention, storage


def _make_event(model: str = "gpt-4o", prompt_tokens: int = 1000, completion_tokens: int = 1000) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "timestamp": int(time.time()),
        "provider": "openai",
        "model": model,
        "request_json": '{"messages": []}',
        "response_json": '{"content": "ok"}',
        "latency_ms": 50,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "status": "ok",
    }


def test_slow_5s_webhook_does_not_block_worker_draining(tmp_path: Path):
    webhook_hit = threading.Event()
    release_webhook = threading.Event()

    class SlowWebhookHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            webhook_hit.set()
            # Simulate a 5-second slow webhook endpoint
            release_webhook.wait(timeout=5.0)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, format, *args):
            pass  # silence test output

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowWebhookHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    repo_root = Path(__file__).resolve().parent.parent
    script = tmp_path / "slow_webhook_worker.py"
    script.write_text(
        f"""
import sqlite3
import time
import uuid
import llm_inspector
from llm_inspector import budgets, queue_worker

# Keep batch window short for fast test turnaround
queue_worker._BATCH_WINDOW = 0.1

llm_inspector.auto()
budgets.set_budget(
    scope_type="global",
    threshold=0.0001,
    period="all_time",
    notify_webhook="http://127.0.0.1:{port}/slow-webhook",
)

def make_evt():
    return {{
        "id": str(uuid.uuid4()),
        "timestamp": int(time.time()),
        "provider": "openai",
        "model": "gpt-4o",
        "request_json": '{{"messages": []}}',
        "response_json": '{{"content": "ok"}}',
        "latency_ms": 50,
        "prompt_tokens": 1000,
        "completion_tokens": 1000,
        "status": "ok",
    }}

t0 = time.monotonic()
# Trigger batch 1 -> writes row 1 and fires slow 5s webhook asynchronously
llm_inspector.enqueue_event(make_evt())
time.sleep(0.35)

# Enqueue 5 more events while the webhook is sleeping 5s
for _ in range(5):
    llm_inspector.enqueue_event(make_evt())

llm_inspector.flush(timeout=2.0)
elapsed = time.monotonic() - t0
assert elapsed < 3.0, f"Worker blocked on slow webhook: elapsed={{elapsed:.2f}}s"

conn = sqlite3.connect(str(llm_inspector.db_path()))
count = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
conn.close()
assert count == 6, f"Expected 6 drained rows, got {{count}}"
""",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root)
    try:
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert result.returncode == 0, f"stderr: {result.stderr}\nstdout: {result.stdout}"
        assert webhook_hit.is_set(), "Expected slow webhook endpoint to be hit"
    finally:
        release_webhook.set()
        server.shutdown()
        server.server_close()


def test_webhook_failure_is_logged_and_swallowed(monkeypatch, capsys):
    def failing_urlopen(req, timeout=5):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", failing_urlopen)

    budgets._fire_notification(
        {
            "budget_id": "b-err",
            "scope_type": "global",
            "scope_value": None,
            "threshold": 1.0,
            "period": "day",
            "notify_webhook": "http://127.0.0.1:1/unreachable",
            "notify_slack": None,
        },
        current_spend=2.0,
    )

    captured = capsys.readouterr()
    assert "webhook notification failed" in captured.err


def test_anomaly_and_retention_checks_throttled_to_60s(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "throttle.db"
    monkeypatch.setattr(storage, "_DB_PATH", db_file)

    conn = storage.get_connection()
    try:
        anomaly_calls = 0
        retention_calls = 0
        budget_calls = 0

        def fake_anomalies():
            nonlocal anomaly_calls
            anomaly_calls += 1
            return []

        def fake_retention():
            nonlocal retention_calls
            retention_calls += 1
            return {}

        def fake_budgets():
            nonlocal budget_calls
            budget_calls += 1
            return []

        monkeypatch.setattr(anomalies, "run_anomaly_checks", fake_anomalies)
        monkeypatch.setattr(retention, "run_retention_check", fake_retention)
        monkeypatch.setattr(budgets, "check_budgets", fake_budgets)
        monkeypatch.setattr(queue_worker, "_last_anomaly_check", None)
        monkeypatch.setattr(queue_worker, "_last_retention_check", None)
        monkeypatch.setattr(queue_worker, "_ANOMALY_CHECK_INTERVAL_S", 60.0)
        monkeypatch.setattr(queue_worker, "_RETENTION_CHECK_INTERVAL_S", 60.0)

        fake_now = 1000.0
        monkeypatch.setattr(queue_worker.time, "monotonic", lambda: fake_now)

        # Flush #1 at t=1000: all three run
        queue_worker._flush(conn, [_make_event()])
        assert budget_calls == 1
        assert anomaly_calls == 1
        assert retention_calls == 1

        # Flush #2 at t=1030 (+30s): only budgets run; anomalies & retention throttled
        fake_now = 1030.0
        queue_worker._flush(conn, [_make_event()])
        assert budget_calls == 2
        assert anomaly_calls == 1
        assert retention_calls == 1

        # Flush #3 at t=1061 (+61s): anomalies & retention run again
        fake_now = 1061.0
        queue_worker._flush(conn, [_make_event()])
        assert budget_calls == 3
        assert anomaly_calls == 2
        assert retention_calls == 2
    finally:
        conn.close()
