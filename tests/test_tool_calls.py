"""Live tool-call capture test for OpenAI-compatible (DeepSeek) calls."""

import json
import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
def test_openai_tool_calls_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not found in env")

    client = openai.OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    response = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "What is the weather in Mumbai? Use the get_weather tool."}],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get the current weather for a city",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string", "description": "City name"}},
                        "required": ["city"],
                    },
                },
            }
        ],
        tool_choice="auto",
    )

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM traces ORDER BY timestamp DESC LIMIT 1").fetchone()
    finally:
        conn.close()

    assert row is not None
    choice = response.choices[0]
    if row["tool_calls"] is None:
        assert choice.finish_reason != "tool_calls"
    else:
        data = json.loads(row["tool_calls"])
        assert isinstance(data, list) and len(data) > 0
        assert data[0]["function"]["name"] == "get_weather"
        assert row["span_type"] == "llm_call"
