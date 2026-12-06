"""Tests for hardened secret redaction patterns, header scrubbing, and pre-queue execution (Task 1)."""

import json
import sqlite3
import sys
import types
from pathlib import Path

import pytest

from llm_inspector import queue_worker, storage
from llm_inspector.config import _config, configure
from llm_inspector.redaction import REDACTION_PLACEHOLDER, redact_event, redact_text


@pytest.fixture(autouse=True)
def reset_redaction_config():
    _config.clear()
    yield
    _config.clear()


@pytest.mark.parametrize(
    "label,secret",
    [
        ("openai_legacy", "sk-AbCdEf1234567890GhIjKlMnOpQrStUv"),
        ("openai_proj", "sk-proj-AbCdEf1234567890_XyZ-9876543210"),
        ("anthropic", "sk-ant-api03-AbCdEf1234567890_XyZ-9876543210"),
        ("openrouter", "sk-or-v1-1234567890abcdef1234567890abcdef"),
        ("google", "AIza" + "SyFakeGoogleKey0123456789_ABCDEFGHI"),
        ("groq", "gsk_AbCdEf1234567890GhIjKlMnOpQrStUv"),
        ("xai", "xai-AbCdEf1234567890GhIjKlMnOpQrStUv"),
        ("github_ghp", "ghp_1234567890abcdef1234567890abcdef1234"),
        ("github_gho", "gho_1234567890abcdef1234567890abcdef1234"),
        ("github_pat", "github_pat_11ABCDEFG0123456789_abcdefghijklmnop"),
        ("aws_akia", "AKIAIOSFODNN7EXAMPLE"),
        ("aws_asia", "ASIAIOSFODNN7EXAMPLE"),
        ("slack_xoxb", "xoxb-123456789012-1234567890123-AbCdEfGhIjKlMnOp"),
        ("slack_xoxp", "xoxp-123456789012-1234567890123-AbCdEfGhIjKlMnOp"),
        ("bearer_token", "Bearer tok_fake_secret_value_12345678"),
        ("auth_header_basic", "Authorization: Basic dXNlcjpwYXNzMTIzNA=="),
        ("auth_header_token", "Authorization: Token my_secret_token_987654"),
        (
            "jwt",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
            "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        ),
    ],
)
def test_api_key_patterns_redacted(label, secret):
    configure(redact_api_keys=True)
    text = f"Using credential {secret} for upstream call"
    redacted, was_redacted = redact_text(text)
    assert was_redacted is True, f"{label} was not redacted"
    assert secret not in redacted, f"{label} leaked in {redacted!r}"
    assert REDACTION_PLACEHOLDER in redacted


@pytest.mark.parametrize(
    "label,safe_text",
    [
        ("normal_prose", "Please explain scikit-learn pipelines and authorization checks."),
        ("short_sk", "Using sk-learn for classification tasks."),
        ("uuid", "Trace id 550e8400-e29b-41d4-a716-446655440000 completed."),
        ("git_sha1", "Commit e3b0c44298fc1c149afbf4c8996fb92427ae41e4 deployed."),
        ("git_sha256", "Digest 2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae."),
        ("bearer_prose", "Bearer of good news today."),
    ],
)
def test_negative_cases_not_redacted(label, safe_text):
    configure(redact_api_keys=True)
    redacted, was_redacted = redact_text(safe_text)
    assert was_redacted is False, f"False positive for {label}: {redacted!r}"
    assert redacted == safe_text


def test_request_payload_headers_and_api_key_fields_redacted():
    configure(redact_api_keys=True)
    payload = {
        "model": "gpt-4o",
        "api_key": "custom-unprefixed-secret",
        "headers": {
            "Authorization": "CustomScheme abcdefghijkl",
            "X-Request-Id": "req-123",
        },
        "default_headers": {"x-api-key": "anthropic-custom-val"},
        "extra_headers": {"api-key": "azure-custom-val"},
        "messages": [{"role": "user", "content": "hello"}],
    }
    evt = {
        "request_json": json.dumps(payload),
        "response_json": None,
        "error_message": None,
    }
    res = redact_event(evt)
    assert res["redacted"] == 1
    parsed = json.loads(res["request_json"])
    assert parsed["api_key"] == REDACTION_PLACEHOLDER
    assert parsed["headers"]["Authorization"] == REDACTION_PLACEHOLDER
    assert parsed["headers"]["X-Request-Id"] == "req-123"
    assert parsed["default_headers"]["x-api-key"] == REDACTION_PLACEHOLDER
    assert parsed["extra_headers"]["api-key"] == REDACTION_PLACEHOLDER


def test_redaction_runs_before_enqueue_in_caller_thread(monkeypatch):
    configure(redact_api_keys=True)
    secret = "sk-ant-api03-CallerThreadSecret1234567890"
    queued_items = []

    class SpyQueue:
        def put(self, item, block=True, timeout=None):
            queued_items.append(item)

        def put_nowait(self, item):
            self.put(item, block=False)

        def get(self, block=True, timeout=None):
            raise queue_worker.queue.Empty

    monkeypatch.setattr(queue_worker, "_event_queue", SpyQueue())

    raw_event = {
        "id": "e1",
        "timestamp": 1700000000,
        "provider": "anthropic",
        "model": "claude-3-5-sonnet-20241022",
        "request_json": json.dumps({"extra_headers": {"x-api-key": secret}}),
        "response_json": None,
        "error_message": f"Auth failed with {secret}",
        "status": "error",
    }
    queue_worker.enqueue_event(raw_event)

    assert len(queued_items) == 1
    stored_in_queue = queued_items[0]
    assert secret not in stored_in_queue["request_json"]
    assert secret not in stored_in_queue["error_message"]
    assert stored_in_queue["redacted"] == 1


def test_provider_error_row_in_db_has_redacted_key(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "err_redaction.db"
    monkeypatch.setattr(storage, "_DB_PATH", db_file)

    # Install fake OpenAI SDK module
    openai_pkg = types.ModuleType("openai")
    res_pkg = types.ModuleType("openai.resources")
    chat_pkg = types.ModuleType("openai.resources.chat")
    comp_mod = types.ModuleType("openai.resources.chat.completions")

    secret = "sk-proj-RealLookingFakeSecret1234567890"

    class Completions:
        def __init__(self):
            self._client = types.SimpleNamespace(base_url="https://api.openai.com/v1")

        def create(self, *args, **kwargs):
            raise RuntimeError(f"401 Invalid token: Bearer {secret}")

    class AsyncCompletions:
        async def create(self, *args, **kwargs):
            pass

    comp_mod.Completions = Completions
    comp_mod.AsyncCompletions = AsyncCompletions

    for name, mod in [
        ("openai", openai_pkg),
        ("openai.resources", res_pkg),
        ("openai.resources.chat", chat_pkg),
        ("openai.resources.chat.completions", comp_mod),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)

    import llm_inspector.patches.openai_patch as op
    monkeypatch.setattr(op, "_real_create", op._real_create)
    monkeypatch.setattr(op, "_real_async_create", op._real_async_create)
    monkeypatch.setattr(op, "_patched", False)
    op.patch_openai()

    # Keep worker unstarted so flush_worker writes directly to tmp_path DB
    monkeypatch.setattr(queue_worker, "_worker_thread", None)
    fresh_q = queue_worker.queue.Queue(maxsize=50)
    monkeypatch.setattr(queue_worker, "_event_queue", fresh_q)

    configure(redact_api_keys=True)
    with pytest.raises(RuntimeError):
        comp_mod.Completions().create(
            model="gpt-4o",
            extra_headers={"Authorization": f"Bearer {secret}"},
            messages=[{"role": "user", "content": "hi"}],
        )

    queue_worker.flush_worker(timeout=2.0)

    conn = sqlite3.connect(str(db_file))
    try:
        row = conn.execute(
            "SELECT status, error_message, request_json, redacted FROM traces"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    status, error_message, request_json, redacted = row
    assert status == "error"
    assert secret not in error_message
    assert secret not in request_json
    assert REDACTION_PLACEHOLDER in error_message
    assert REDACTION_PLACEHOLDER in request_json
    assert redacted == 1


def test_sdk_capture_redacts_exactly_once_and_skips_in_enqueue(monkeypatch):
    """record_ok_event / record_error_event redact once before enqueue; enqueue_event skips re-redaction."""
    import llm_inspector.redaction as red_mod
    from llm_inspector.patches.common import record_error_event, record_ok_event

    configure(redact_api_keys=True, redact_emails=True)

    call_count = 0
    real_redact_event = red_mod.redact_event

    def counting_redact_event(evt):
        nonlocal call_count
        call_count += 1
        return real_redact_event(evt)

    monkeypatch.setattr(red_mod, "redact_event", counting_redact_event)

    queued = []

    class SpyQueue:
        def put_nowait(self, item):
            queued.append(item)

    monkeypatch.setattr(queue_worker, "_event_queue", SpyQueue())

    # 1. Clean SDK call (no secrets, redacted==0) -> still redacted once, NOT twice
    record_ok_event(
        provider="openai",
        model="gpt-4o-mini",
        request_json=json.dumps({"messages": [{"role": "user", "content": "Hello world"}]}),
        response_json=json.dumps({"content": "Hi"}),
        start_time=0.0,
    )
    assert call_count == 1
    assert len(queued) == 1
    assert "_redaction_done" not in queued[0]
    assert queued[0]["redacted"] == 0

    # 2. Dirty SDK error call -> still redacted once, NOT twice or thrice
    secret = "sk-proj-OnceOnlySecret1234567890"
    record_error_event(
        provider="openai",
        model="gpt-4o-mini",
        request_json=json.dumps({"extra_headers": {"Authorization": f"Bearer {secret}"}}),
        exc=RuntimeError(f"Bad key {secret}"),
        start_time=0.0,
    )
    assert call_count == 2
    assert len(queued) == 2
    assert "_redaction_done" not in queued[1]
    assert queued[1]["redacted"] == 1
    assert secret not in queued[1]["request_json"]
    assert secret not in queued[1]["error_message"]

    # 3. Pre-redacted event passed directly to enqueue_event -> skipped cleanly
    raw_secret = "sk-ant-api03-AlreadyMarked1234567890"
    queue_worker.enqueue_event(
        {
            "id": "pre-redacted",
            "timestamp": 1700000000,
            "provider": "manual",
            "model": "custom",
            "request_json": json.dumps({"note": raw_secret}),
            "redacted": 1,
        }
    )
    assert call_count == 2  # skipped!
    assert len(queued) == 3
    assert queued[2]["redacted"] == 1


def test_manual_enqueue_without_redacted_flag_still_redacts(monkeypatch):
    """Manual/injected events passed directly to enqueue_event must still be redacted in caller thread."""
    import llm_inspector.redaction as red_mod

    configure(redact_api_keys=True, redact_emails=True)

    call_count = 0
    real_redact_event = red_mod.redact_event

    def counting_redact_event(evt):
        nonlocal call_count
        call_count += 1
        return real_redact_event(evt)

    monkeypatch.setattr(red_mod, "redact_event", counting_redact_event)

    queued = []

    class SpyQueue:
        def put_nowait(self, item):
            queued.append(item)

    monkeypatch.setattr(queue_worker, "_event_queue", SpyQueue())

    secret = "sk-proj-ManualEventSecret1234567890"
    queue_worker.enqueue_event(
        {
            "id": "manual-1",
            "timestamp": 1700000000,
            "provider": "span",
            "model": "agent_step",
            "request_json": json.dumps({"prompt": f"Email me@example.com with {secret}"}),
            "response_json": None,
            "error_message": f"Failed for {secret}",
            "redacted": 0,
        }
    )
    assert call_count == 1
    assert len(queued) == 1
    assert queued[0]["redacted"] == 1
    assert secret not in queued[0]["request_json"]
    assert "me@example.com" not in queued[0]["request_json"]
    assert secret not in queued[0]["error_message"]
