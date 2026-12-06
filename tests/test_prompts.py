"""Prompt versioning unit tests and live prompt context-tagging test."""

import os
import sqlite3

import pytest
from dotenv import load_dotenv

import llm_inspector


def test_prompt_registry_and_versioning():
    p1 = llm_inspector.register_prompt("greeting", "Hello, how can I help?")
    assert p1["version"] == 1
    assert p1["text"] == "Hello, how can I help?"
    prompt_id = p1["prompt_id"]

    p2 = llm_inspector.register_prompt("greeting", "Hi! How can I assist you today?")
    assert p2["version"] == 2
    assert p2["text"] == "Hi! How can I assist you today?"
    assert p2["prompt_id"] == prompt_id

    g_latest = llm_inspector.get_prompt("greeting")
    assert g_latest["version"] == 2
    assert g_latest["text"] == "Hi! How can I assist you today?"

    g_v1 = llm_inspector.get_prompt("greeting", version=1)
    assert g_v1["version"] == 1
    assert g_v1["text"] == "Hello, how can I help?"

    versions = llm_inspector.get_prompt_versions("greeting")
    assert len(versions) == 2
    assert versions[0]["version"] == 1
    assert versions[1]["version"] == 2

    with pytest.raises(ValueError):
        llm_inspector.get_prompt("nonexistent")


@pytest.mark.live
def test_prompt_context_tagging_live(auto_inspector):
    openai = pytest.importorskip("openai")
    load_dotenv()
    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        pytest.skip("DEEPSEEK_API_KEY is not configured in .env or environment")

    p1 = llm_inspector.register_prompt("greeting_live", "Hello, how can I help?")
    p2 = llm_inspector.register_prompt("greeting_live", "Hi! How can I assist you today?")
    prompt_id = p1["prompt_id"]

    client = openai.OpenAI(api_key=api_key, base_url="https://api.deepseek.com")
    prompt = llm_inspector.get_prompt("greeting_live")
    assert prompt["version"] == p2["version"]

    client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": prompt["text"]}],
        max_tokens=10,
        temperature=0,
    )
    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    try:
        row = conn.execute(
            "SELECT prompt_id, prompt_version, model FROM traces ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        assert row is not None
        assert row[0] == prompt_id
        assert row[1] == 2

        client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "user", "content": "Tell me a joke"}],
            max_tokens=10,
            temperature=0,
        )
        llm_inspector.flush(timeout=3.0)

        row2 = conn.execute(
            "SELECT prompt_id, prompt_version, model FROM traces ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        assert row2 is not None
        assert row2[0] is None
        assert row2[1] is None
    finally:
        conn.close()
