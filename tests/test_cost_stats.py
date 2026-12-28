"""Tests for SQL-aggregated /api/stats/cost endpoint (Task 5)."""

import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from llm_inspector import server, storage


def _legacy_cost_stats(conn, now: float) -> dict:
    """Reference implementation matching the original Python row-by-row logic."""
    rows = conn.execute(
        "SELECT model, prompt_tokens, completion_tokens, timestamp FROM traces"
    ).fetchall()
    pricing_map = server._get_pricing_map(conn)

    day_sec = 24 * 3600
    week_sec = 7 * day_sec

    cost_today = 0.0
    cost_week = 0.0
    cost_all = 0.0

    for row in rows:
        c = server._compute_cost(
            row["model"], row["prompt_tokens"], row["completion_tokens"], pricing_map
        )
        if c is not None:
            cost_all += c
            if now - row["timestamp"] <= week_sec:
                cost_week += c
            if now - row["timestamp"] <= day_sec:
                cost_today += c

    return {
        "today": round(cost_today, 6),
        "week": round(cost_week, 6),
        "all": round(cost_all, 6),
    }


def test_cost_stats_matches_legacy_totals(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "cost_stats.db"
    monkeypatch.setattr(storage, "_DB_PATH", db_file)

    fixed_now = 1_800_000_000.0
    monkeypatch.setattr(server.time, "time", lambda: fixed_now)

    conn = server._get_conn()
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO model_pricing "
                "(model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified) "
                "VALUES (?, ?, ?, ?, ?)",
                ("gpt-4o", "openai", 0.005, 0.015, "2026-07-08T12:00:00"),
            )
            conn.execute(
                "INSERT OR REPLACE INTO model_pricing "
                "(model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified) "
                "VALUES (?, ?, ?, ?, ?)",
                ("claude-3-5-sonnet-20241022", "anthropic", 0.003, 0.015, "2026-07-08T12:00:00"),
            )

            samples = [
                # Today (within 24h)
                ("openai", "gpt-4o", 1200, 350, int(fixed_now - 600), "ok"),
                ("anthropic", "claude-3-5-sonnet-20241022", 800, 400, int(fixed_now - 3600), "ok"),
                # Partial NULL tokens (error trace) — must be ignored just like legacy
                ("openai", "gpt-4o", 500, None, int(fixed_now - 100), "error"),
                # Unpriced model — must be ignored
                ("ollama", "llama3-local", 2000, 1000, int(fixed_now - 200), "ok"),
                # This week (3 days ago, outside today)
                ("openai", "gpt-4o", 2500, 900, int(fixed_now - 3 * 86400), "ok"),
                ("anthropic", "claude-3-5-sonnet-20241022", 1500, 700, int(fixed_now - 5 * 86400), "ok"),
                # Older than a week (30 days ago)
                ("openai", "gpt-4o", 4000, 1200, int(fixed_now - 30 * 86400), "ok"),
            ]

            for provider, model, pt, ct, ts, status in samples:
                conn.execute(
                    """
                    INSERT INTO traces (
                        id, timestamp, provider, model, request_json, response_json,
                        latency_ms, prompt_tokens, completion_tokens, status
                    ) VALUES (?, ?, ?, ?, '{}', '{}', 100, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), ts, provider, model, pt, ct, status),
                )

        expected = _legacy_cost_stats(conn, fixed_now)
    finally:
        conn.close()

    client = TestClient(server.app, base_url="http://localhost")
    resp = client.get("/api/stats/cost")
    assert resp.status_code == 200
    actual = resp.json()

    assert set(actual.keys()) == {"today", "week", "all"}
    assert actual == expected
    assert actual["today"] > 0
    assert actual["week"] > actual["today"]
    assert actual["all"] > actual["week"]


def test_cost_stats_empty_db(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "empty_cost.db"
    monkeypatch.setattr(storage, "_DB_PATH", db_file)

    client = TestClient(server.app, base_url="http://localhost")
    resp = client.get("/api/stats/cost")
    assert resp.status_code == 200
    assert resp.json() == {"today": 0.0, "week": 0.0, "all": 0.0}
