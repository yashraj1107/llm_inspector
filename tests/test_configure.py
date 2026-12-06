"""Tests for programmatic provider configuration and replay."""

import json
import os
import time

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

import llm_inspector
from llm_inspector.server import app
from llm_inspector.storage import get_connection


@pytest.mark.live
def test_programmatic_configure_and_replay(monkeypatch, auto_inspector):
    load_dotenv()
    backup_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not backup_key:
        pytest.skip("DEEPSEEK_API_KEY not found in env.")

    # Unset DEEPSEEK_API_KEY from environment to prove programmatic config is used
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    llm_inspector.configure(
        deepseek_api_key=backup_key,
        deepseek_base_url="https://api.deepseek.com",
    )

    conn = get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM traces WHERE id = 'test-deepseek-configure-trace-id'")
            conn.execute(
                """
                INSERT INTO traces (
                    id, timestamp, provider, model, request_json, status, error_message, tags
                ) VALUES (
                    'test-deepseek-configure-trace-id', ?, 'deepseek', 'deepseek-chat',
                    ?, 'ok', NULL, 'test-config'
                );
                """,
                (
                    int(time.time()),
                    json.dumps(
                        {
                            "model": "deepseek-chat",
                            "messages": [{"role": "user", "content": "Say: hello configure test"}],
                        }
                    ),
                ),
            )
    finally:
        conn.close()

    client = TestClient(app, base_url="http://localhost")

    resp = client.get("/api/providers/available")
    assert resp.status_code == 200
    providers = resp.json()
    ds_prov = next((p for p in providers if p["provider"] == "deepseek"), None)
    assert ds_prov is not None
    assert ds_prov["available"] is True

    resp = client.post("/api/traces/test-deepseek-configure-trace-id/replay", json={})
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("success") is True
    assert data.get("new_trace_id") is not None
