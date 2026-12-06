"""Idempotent test injecting synthetic traces into the isolated DB."""

import json
import time

from llm_inspector.storage import get_connection


def test_inject_trace_idempotent():
    trace_id = "france-germany-test"
    req = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": "What is the capital of France?"},
        ],
    }
    resp = {"content": "The capital of France is Paris."}

    conn = get_connection()
    try:
        for _ in range(2):
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO traces (
                        id, timestamp, provider, model, request_json, response_json,
                        latency_ms, prompt_tokens, completion_tokens, status,
                        error_message, user_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trace_id,
                        int(time.time()),
                        "openai",
                        "deepseek-chat",
                        json.dumps(req),
                        json.dumps(resp),
                        1000,
                        10,
                        10,
                        "ok",
                        None,
                        None,
                    ),
                )

        rows = conn.execute(
            "SELECT id, provider, model, status FROM traces WHERE id = ?",
            (trace_id,),
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    assert rows[0][1:] == ("openai", "deepseek-chat", "ok")
