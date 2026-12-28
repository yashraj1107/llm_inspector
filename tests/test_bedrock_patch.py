"""Mocked unit test for wrap_bedrock."""

import sqlite3
import unittest.mock as mock

import llm_inspector


def test_bedrock_converse_mocked(auto_inspector):
    mock_client = mock.MagicMock()
    mock_client.converse.return_value = {
        "output": {
            "message": {
                "content": [{"type": "text", "text": "London is the capital."}]
            }
        },
        "usage": {
            "inputTokens": 10,
            "outputTokens": 5,
        },
        "stopReason": "end_turn",
    }

    wrapped = llm_inspector.wrap_bedrock(mock_client)
    response = wrapped.converse(
        modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
        messages=[{"role": "user", "content": [{"type": "text", "text": "Capital of UK?"}]}],
    )
    assert response["output"]["message"]["content"][0]["text"] == "London is the capital."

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
    assert row[0] == "bedrock"
    assert row[1] == "anthropic.claude-3-5-sonnet-20241022-v2:0"
    assert row[2] == 10
    assert row[3] == 5
    assert row[4] is not None and "London" in row[4]
    assert row[5] == "ok"
