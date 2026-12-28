"""Mocked unit test for Cohere v2 patch (skipped cleanly if cohere not installed)."""

import sqlite3
import unittest.mock as mock

import pytest

import llm_inspector


def test_cohere_chat_mocked(auto_inspector):
    cohere = pytest.importorskip("cohere")

    mock_response = mock.MagicMock()
    mock_response.message.content = [
        mock.MagicMock(type="text", text="Paris is the capital of France.")
    ]
    mock_response.message.tool_calls = None
    mock_response.usage.tokens.input_tokens = 12
    mock_response.usage.tokens.output_tokens = 8

    with mock.patch("llm_inspector.patches.cohere_patch._real_chat", return_value=mock_response):
        client = cohere.ClientV2(api_key="fake")
        response = client.chat(
            model="command-r-plus",
            messages=[{"role": "user", "content": "Capital of France?"}],
        )
        assert response.message.content[0].text == "Paris is the capital of France."

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    try:
        row = conn.execute(
            "SELECT provider, model, prompt_tokens, completion_tokens, response_json, status "
            "FROM traces ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()

    assert row is not None
    assert row[0] == "cohere"
    assert row[1] == "command-r-plus"
    assert row[2] == 12
    assert row[3] == 8
    assert row[4] is not None and "Paris" in row[4]
    assert row[5] == "ok"
