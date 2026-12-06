"""
examples/demo.py — Seed realistic mocked demo traces into a local SQLite database
with zero API keys or network calls.

Demonstrates:
  - Nested workflow spans (`llm_inspector.span`)
  - Registered & auto-linked prompt (`llm_inspector.register_prompt` / `get_prompt`)
  - Tool-call extraction
  - Streaming response capture with TTFT
  - Error capture with pre-queue secret redaction
  - Replayable prompt + linked diff revision
  - Spend budget configuration & alert banner

Usage:
    python examples/demo.py
    python examples/demo.py --db /tmp/demo_traces.db
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import types
import uuid
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _ensure_mock_openai():
    """Install a minimal mocked OpenAI chat completions client (no network, no keys)."""

    class MockRateLimitError(RuntimeError):
        pass

    def _chunk(text: str | None, prompt_toks: int | None = None, comp_toks: int | None = None):
        delta = types.SimpleNamespace(content=text, role="assistant" if text else None)
        choice = types.SimpleNamespace(delta=delta, finish_reason=None)
        usage = (
            types.SimpleNamespace(prompt_tokens=prompt_toks, completion_tokens=comp_toks)
            if prompt_toks is not None
            else None
        )
        return types.SimpleNamespace(choices=[choice], usage=usage)

    def _stream_iter(chunks_text: list[str], prompt_toks: int, comp_toks: int):
        for i, part in enumerate(chunks_text):
            time.sleep(0.012 if i == 0 else 0.005)
            yield _chunk(part)
        yield _chunk(None, prompt_toks=prompt_toks, comp_toks=comp_toks)

    class Completions:
        def __init__(self, handler):
            self._client = types.SimpleNamespace(base_url="https://api.openai.com/v1")
            self._handler = handler

        def create(self, *args, **kwargs):
            return self._handler(**kwargs)

    class AsyncCompletions:
        async def create(self, *args, **kwargs):
            raise NotImplementedError

    openai_mod = types.ModuleType("openai")
    res_mod = types.ModuleType("openai.resources")
    chat_mod = types.ModuleType("openai.resources.chat")
    comp_mod = types.ModuleType("openai.resources.chat.completions")
    comp_mod.Completions = Completions
    comp_mod.AsyncCompletions = AsyncCompletions

    sys.modules["openai"] = openai_mod
    sys.modules["openai.resources"] = res_mod
    sys.modules["openai.resources.chat"] = chat_mod
    sys.modules["openai.resources.chat.completions"] = comp_mod

    return Completions, MockRateLimitError, _stream_iter


def seed_demo(db_file: Path | None = None) -> Path:
    """Run realistic mocked workflows through llm_inspector and flush to SQLite."""
    Completions, MockRateLimitError, make_stream = _ensure_mock_openai()

    import llm_inspector
    import llm_inspector.patches.openai_patch as openai_patch
    from llm_inspector import storage

    if db_file is not None:
        llm_inspector.configure(db_path=str(db_file))

    llm_inspector.configure(
        redact_api_keys=True,
        redact_emails=True,
    )

    # Ensure our mocked Completions class gets patched cleanly even if openai ran before
    openai_patch._patched = False
    llm_inspector.auto()

    mode = {"kind": "triage"}

    def dispatch(**kwargs):
        k = mode["kind"]
        time.sleep(0.025)
        if k == "triage":
            return types.SimpleNamespace(
                choices=[
                    types.SimpleNamespace(
                        message=types.SimpleNamespace(
                            content="Category: billing_duplicate_charge | Urgency: high",
                            tool_calls=None,
                            function_call=None,
                        )
                    )
                ],
                usage=types.SimpleNamespace(prompt_tokens=64, completion_tokens=18),
            )
        if k == "tool":
            tc = types.SimpleNamespace(
                id="call_lookup_order_42",
                type="function",
                function=types.SimpleNamespace(
                    name="lookup_order_status",
                    arguments='{"order_id": "ORD-98412", "include_invoices": true}',
                ),
            )
            return types.SimpleNamespace(
                choices=[
                    types.SimpleNamespace(
                        message=types.SimpleNamespace(
                            content=None,
                            tool_calls=[tc],
                            function_call=None,
                        )
                    )
                ],
                usage=types.SimpleNamespace(prompt_tokens=92, completion_tokens=29),
            )
        if k == "stream":
            return make_stream(
                [
                    "I checked order ",
                    "ORD-98412: ",
                    "your duplicate invoice ",
                    "has been refunded.",
                ],
                prompt_toks=2400,
                comp_toks=680,
            )
        if k == "error":
            raise MockRateLimitError(
                "429 Too Many Requests for key sk-proj-DemoFakeSecretKey1234567890"
            )
        if k == "replay_orig":
            return types.SimpleNamespace(
                choices=[
                    types.SimpleNamespace(
                        message=types.SimpleNamespace(
                            content=(
                                "SQLite WAL writes changes to a separate -wal file first "
                                "so readers never block writers during normal commits."
                            ),
                            tool_calls=None,
                            function_call=None,
                        )
                    )
                ],
                usage=types.SimpleNamespace(prompt_tokens=42, completion_tokens=22),
            )
        raise AssertionError(f"Unknown demo dispatch mode: {k}")

    client = Completions(dispatch)

    # Register a versioned prompt for replay/prompt management demo
    llm_inspector.register_prompt(
        "support-triage",
        "Classify the support ticket for user@example.com into category and urgency.",
    )
    llm_inspector.register_prompt(
        "support-triage",
        "Classify the support ticket into category, urgency (low/medium/high), and suggested next tool.",
    )

    # Configure a low daily budget so the Budgets view & warning state are populated
    llm_inspector.set_budget(
        scope_type="global",
        threshold=0.01,
        period="day",
    )

    # 1. Nested agent workflow: triage span + tool call + streaming call
    with llm_inspector.span("customer_support_agent", type="workflow"):
        with llm_inspector.span("triage_ticket", type="agent_step"):
            mode["kind"] = "triage"
            llm_inspector.get_prompt("support-triage")
            client.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "Classify incoming support tickets."},
                    {
                        "role": "user",
                        "content": "Hi, customer alice@example.com was charged twice for order ORD-98412.",
                    },
                ],
            )

        with llm_inspector.span("lookup_order_tool", type="tool"):
            mode["kind"] = "tool"
            client.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "user", "content": "Fetch invoice history for order ORD-98412."}
                ],
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "lookup_order_status",
                            "description": "Look up order billing and invoice status.",
                            "parameters": {
                                "type": "object",
                                "properties": {"order_id": {"type": "string"}},
                                "required": ["order_id"],
                            },
                        },
                    }
                ],
            )

        with llm_inspector.span("draft_customer_reply", type="generation"):
            mode["kind"] = "stream"
            stream = client.create(
                model="gpt-4o",
                messages=[
                    {"role": "user", "content": "Draft a concise refund confirmation reply."}
                ],
                stream=True,
                stream_options={"include_usage": True},
            )
            for _chunk in stream:
                pass

    # 2. Failed call inside a span (error capture + pre-queue key redaction)
    try:
        mode["kind"] = "error"
        client.create(
            model="gpt-4o",
            extra_headers={"Authorization": "Bearer sk-proj-HeaderDemoSecret12345678"},
            messages=[{"role": "user", "content": "Fallback billing summary"}],
        )
    except MockRateLimitError:
        pass

    # 3. Replayable prompt trace + simulated replay child trace for DIFF view
    mode["kind"] = "replay_orig"
    client.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": "Answer technical SQLite questions concisely."},
            {"role": "user", "content": "How does SQLite WAL mode improve concurrency?"},
        ],
    )

    llm_inspector.flush(timeout=5.0)

    # Link a synthetic replayed revision under that last trace so Diff tab has rich output
    conn = storage.get_connection()
    try:
        orig_row = conn.execute(
            "SELECT id, timestamp, request_json FROM traces WHERE model = 'gpt-4o-mini' "
            "AND status = 'ok' ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if orig_row is not None:
            orig_id, orig_ts, orig_req = orig_row
            replay_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO traces (
                    id, timestamp, provider, model, request_json, response_json,
                    latency_ms, prompt_tokens, completion_tokens, status,
                    parent_trace_id, root_trace_id, span_type, tags
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    replay_id,
                    int(orig_ts) + 5,
                    "openai",
                    "gpt-4o",
                    orig_req,
                    json.dumps(
                        {
                            "content": (
                                "SQLite WAL writes changes to an append-only -wal file first "
                                "so concurrent readers keep reading a consistent snapshot while "
                                "a writer commits, until periodic checkpoints merge pages back."
                            )
                        }
                    ),
                    38,
                    42,
                    31,
                    "ok",
                    orig_id,
                    orig_id,
                    "llm_call",
                    "replayed",
                ),
            )
            conn.commit()
    finally:
        conn.close()

    # Run budget check so alert_log & warning banner reflect seeded spend cleanly
    from llm_inspector.budgets import check_budgets

    check_budgets()

    resolved = llm_inspector.db_path().resolve()
    print(f"Demo data seeded into {resolved}")
    return resolved


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed mocked demo traces into llm_inspector.")
    parser.add_argument("--db", type=str, default=None, help="Path to target SQLite database.")
    args = parser.parse_args()
    seed_demo(Path(args.db) if args.db else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
