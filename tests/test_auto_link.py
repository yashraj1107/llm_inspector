"""Live test verifying auto-linking inside and outside llm_inspector.span()."""

import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
def test_auto_link_spans_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not set")

    client = openai.OpenAI(api_key=api_key, base_url="https://api.deepseek.com")

    with llm_inspector.span("handle_request", type="custom") as outer:
        client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": "Say: linked"}],
        )

    client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "Say: standalone"}],
    )

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, model, provider, span_type, parent_trace_id, root_trace_id "
            "FROM traces ORDER BY timestamp DESC LIMIT 3"
        ).fetchall()
    finally:
        conn.close()

    span_row = next((r for r in rows if r["provider"] == "span" and r["model"] == outer.name), None)
    inside_row = next((r for r in rows if r["provider"] == "deepseek" and r["parent_trace_id"] is not None), None)
    outside_row = next((r for r in rows if r["provider"] == "deepseek" and r["parent_trace_id"] is None), None)

    assert span_row is not None
    assert inside_row is not None
    assert outside_row is not None
    assert inside_row["parent_trace_id"] == span_row["id"]
    assert inside_row["root_trace_id"] == span_row["id"]
    assert outside_row["root_trace_id"] is None
