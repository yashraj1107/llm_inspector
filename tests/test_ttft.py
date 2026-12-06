"""Live Time-To-First-Token (TTFT) capture test for streaming completions."""

import json
import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
def test_openai_ttft_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not found in env")

    client = openai.OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "Count from 1 to 20, one number per line."}],
        stream=True,
        stream_options={"include_usage": True},
    )

    for chunk in response:
        _ = chunk

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM traces ORDER BY timestamp DESC LIMIT 1").fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row["ttft_ms"] is not None and row["ttft_ms"] > 0
    assert row["latency_ms"] is not None
    assert row["ttft_ms"] < row["latency_ms"]
    assert json.loads(row["response_json"]).get("content")
