"""Async OpenAI & Anthropic patch tests (mocked test offline, live DeepSeek marked @pytest.mark.live)."""

import json
import os
import sqlite3
from unittest import mock

import pytest
from dotenv import load_dotenv

import llm_inspector


@pytest.mark.live
async def test_async_openai_deepseek_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not found in env")

    client = openai.AsyncOpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    response = await client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "Say: async works"}],
    )
    assert response.choices[0].message.content is not None

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM traces WHERE provider = 'deepseek' AND span_type = 'llm_call' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row["status"] == "ok"
    assert "content" in json.loads(row["response_json"])


@pytest.mark.live
async def test_async_openai_span_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY not found in env")

    client = openai.AsyncOpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    with llm_inspector.span("async_request") as s:
        span_id = s.span_id
        await client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": "Say: context works"}],
        )

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        span_row = conn.execute("SELECT * FROM traces WHERE id = ?", (span_id,)).fetchone()
        child_row = conn.execute(
            "SELECT * FROM traces WHERE parent_trace_id = ? ORDER BY timestamp DESC LIMIT 1",
            (span_id,),
        ).fetchone()
    finally:
        conn.close()

    assert span_row is not None
    assert child_row is not None
    assert child_row["root_trace_id"] == span_row["root_trace_id"]


async def test_async_anthropic_mocked(auto_inspector):
    anthropic = pytest.importorskip("anthropic")

    mock_resp = mock.MagicMock()
    mock_resp.content = [mock.MagicMock(type="text", text="hello mock")]
    mock_resp.usage = mock.MagicMock(input_tokens=4, output_tokens=5)

    mock_async_create = mock.AsyncMock(return_value=mock_resp)

    with mock.patch("llm_inspector.patches.anthropic_patch._real_async_create", mock_async_create):
        client = anthropic.AsyncAnthropic(api_key="fake")
        response = await client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=10,
            messages=[{"role": "user", "content": "Say hello"}],
        )
        assert response.content[0].text == "hello mock"

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    try:
        row = conn.execute(
            "SELECT provider, model, status FROM traces WHERE provider = 'anthropic' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row[2] == "ok"
