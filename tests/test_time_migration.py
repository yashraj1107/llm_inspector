"""Tests for utcnow()/utcfromtimestamp() migration via llm_inspector._time."""

import datetime
import time
import uuid

from llm_inspector import anomalies, budgets, retention
from llm_inspector._time import utcfromtimestamp_naive, utcnow_naive
from llm_inspector.storage import get_connection


def test_utcnow_naive_format_and_compatibility():
    dt = utcnow_naive()
    assert dt.tzinfo is None
    iso = dt.isoformat()
    # Naive ISO string has no timezone suffix (+00:00 or Z)
    assert "+" not in iso and not iso.endswith("Z")
    # Matches utcnow() contract round-trip
    assert datetime.datetime.fromisoformat(iso) == dt

    ts = 1_700_000_000.0
    dt_ts = utcfromtimestamp_naive(ts)
    assert dt_ts.tzinfo is None
    assert dt_ts == datetime.datetime(2023, 11, 14, 22, 13, 20)


def test_budget_anomaly_retention_compare_legacy_and_new_timestamps():
    conn = get_connection()
    now_naive = utcnow_naive()
    now_ts = time.time()

    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO model_pricing "
                "(model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified) "
                "VALUES ('gpt-4o', 'openai', 0.005, 0.015, ?)",
                (now_naive.isoformat(),),
            )
            # Recent high-cost + error traces in current window
            for i in range(6):
                conn.execute(
                    "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, "
                    "latency_ms, prompt_tokens, completion_tokens, status) "
                    "VALUES (?, ?, 'openai', 'gpt-4o', '{}', '{}', 100, 1000, 1000, ?)",
                    (f"mig-{i}-{uuid.uuid4()}", now_ts - 300, "error" if i < 3 else "ok"),
                )

        # 1. Budget alert dedup against a pre-existing legacy naive-UTC row (10 min ago)
        b = budgets.set_budget("global", threshold=0.001, period="day")
        ten_min_ago_legacy_iso = (now_naive - datetime.timedelta(minutes=10)).isoformat()
        with conn:
            conn.execute(
                "INSERT INTO alert_log (id, budget_id, triggered_at, current_spend, threshold, message, acknowledged, alert_type) "
                "VALUES (?, ?, ?, 0.05, 0.001, 'legacy alert', 0, 'budget')",
                (str(uuid.uuid4()), b["budget_id"], ten_min_ago_legacy_iso),
            )
        # Dedup check compares new utcnow_naive() - 1h against legacy string -> must suppress duplicate
        assert budgets.check_budgets() == []

        # Backdate legacy alert >2h ago -> must fire new alert with new utcnow_naive() timestamp
        two_hours_ago_iso = (now_naive - datetime.timedelta(hours=2)).isoformat()
        with conn:
            conn.execute("UPDATE alert_log SET triggered_at = ? WHERE budget_id = ?", (two_hours_ago_iso, b["budget_id"]))
        fired = budgets.check_budgets()
        assert len(fired) == 1
        trig_row = conn.execute(
            "SELECT triggered_at FROM alert_log WHERE budget_id = ? ORDER BY triggered_at DESC LIMIT 1",
            (b["budget_id"],),
        ).fetchone()
        assert trig_row is not None and "+" not in trig_row[0]

        # 2. Anomaly alert dedup against a legacy naive-UTC alert row (10 min ago)
        with conn:
            conn.execute(
                "INSERT INTO alert_log (id, budget_id, triggered_at, current_spend, threshold, message, acknowledged, alert_type) "
                "VALUES (?, 'anomaly_error_rate', ?, 0.5, 0.25, 'legacy anom', 0, 'anomaly')",
                (str(uuid.uuid4()), ten_min_ago_legacy_iso),
            )
        assert anomalies.run_anomaly_checks() == []

        # Backdate anomaly alert >2h ago -> triggers again
        with conn:
            conn.execute(
                "UPDATE alert_log SET triggered_at = ? WHERE budget_id = 'anomaly_error_rate'",
                (two_hours_ago_iso,),
            )
        anom_fired = anomalies.run_anomaly_checks()
        assert any(a["type"] == "error_rate" for a in anom_fired)

        # 3. Retention check compares legacy naive settings['last_purge_at'] cleanly
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('last_purge_at', ?, ?)",
                (ten_min_ago_legacy_iso, ten_min_ago_legacy_iso),
            )
        assert retention.run_retention_check() == {"skipped": True}

        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES ('last_purge_at', ?, ?)",
                (two_hours_ago_iso, two_hours_ago_iso),
            )
        res = retention.run_retention_check()
        assert "deleted" in res
        stored_iso = conn.execute("SELECT value FROM settings WHERE key = 'last_purge_at'").fetchone()[0]
        assert "+" not in stored_iso
    finally:
        conn.close()
