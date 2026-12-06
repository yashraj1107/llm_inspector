"""Live test verifying OpenAI client built BEFORE llm_inspector.auto() is still patched."""

import json
import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
def test_openai_import_order_live():
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY environment variable is not set")

    # Build client intentionally BEFORE llm_inspector.auto()
    client = openai.OpenAI(api_key=api_key, base_url="https://api.deepseek.com")

    llm_inspector.auto()
    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=[
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": "Reply with exactly one sentence: what is 2 + 2?"},
        ],
        max_tokens=64,
        temperature=0,
    )
    assert response.choices[0].message.content

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        rows_after = conn.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
        row = conn.execute("SELECT * FROM traces ORDER BY timestamp DESC LIMIT 1").fetchone()
    finally:
        conn.close()

    assert rows_after == 1
    assert row is not None
    assert row["provider"] == "deepseek"
    assert row["model"] == "deepseek-chat"
    assert json.loads(row["request_json"])
    assert json.loads(row["response_json"])
    assert row["status"] == "ok"
