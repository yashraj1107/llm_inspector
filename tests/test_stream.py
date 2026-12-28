"""Live streaming capture test for OpenAI-compatible (DeepSeek) calls."""

import json
import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
def test_openai_streaming_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not set")

    client = openai.OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "Write a 1-sentence haiku about coding."}],
        stream=True,
        stream_options={"include_usage": True},
    )

    chunks = [chunk.choices[0].delta.content for chunk in response if chunk.choices and chunk.choices[0].delta.content]
    assert "".join(chunks)

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM traces ORDER BY timestamp DESC LIMIT 1").fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row["provider"] == "deepseek"
    assert row["model"] == "deepseek-chat"
    assert json.loads(row["response_json"]).get("content")
