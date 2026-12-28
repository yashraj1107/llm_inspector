"""Live multi-provider smoke tests for Anthropic and Gemini."""

import json
import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
def test_anthropic_live(auto_inspector):
    anthropic = pytest.importorskip("anthropic")
    load_dotenv()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        pytest.skip("ANTHROPIC_API_KEY not set")

    client = anthropic.Anthropic(api_key=api_key)
    model = "claude-3-haiku-20240307"
    resp = client.messages.create(
        model=model,
        max_tokens=64,
        messages=[{"role": "user", "content": "Reply with exactly one sentence: what is 2 + 2?"}],
    )
    assert resp.content

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM traces WHERE provider = 'anthropic' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row["model"] == model
    assert json.loads(row["request_json"])
    assert json.loads(row["response_json"])
    assert row["prompt_tokens"] is not None
    assert row["completion_tokens"] is not None
    assert row["status"] == "ok"


@pytest.mark.live
def test_gemini_live(auto_inspector):
    genai = pytest.importorskip("google.genai")
    load_dotenv()
    api_key = (
        os.environ.get("GEMINI_API_KEY", "") or os.environ.get("GOOGLE_API_KEY", "")
    ).strip()
    if not api_key:
        pytest.skip("GEMINI_API_KEY / GOOGLE_API_KEY not set")

    client = genai.Client(api_key=api_key)
    model = "gemini-2.5-flash"
    resp = client.models.generate_content(
        model=model,
        contents="Reply with exactly one sentence: what is 2 + 2?",
    )
    assert resp.text

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM traces WHERE provider = 'gemini' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row["model"] == model
    assert json.loads(row["request_json"])
    assert json.loads(row["response_json"])
    assert row["prompt_tokens"] is not None
    assert row["completion_tokens"] is not None
    assert row["status"] == "ok"
