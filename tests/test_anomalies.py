import time
import uuid
import pytest
from fastapi.testclient import TestClient

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.server import app
from llm_inspector.anomalies import (
    check_error_rate_anomaly, check_latency_anomaly, check_cost_anomaly, run_anomaly_checks
)
from llm_inspector.budgets import get_alert_log


def test_anomalies_pipeline(auto_inspector):
    conn = get_connection()
    now = time.time()
    
    # 0. Insert mock traces for error rate test:
    # 10 traces within last hour: 3 error, 7 ok
    err_trace_ids = []
    lat_trace_ids = []
    for i in range(10):
        t_id = f"trace-anom-err-{i}-" + str(uuid.uuid4())
        err_trace_ids.append(t_id)
        status = "error" if i < 3 else "ok"
        with conn:
            conn.execute(
                "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (t_id, now - 600, "openai", "gpt-4o", "{}", "{}", None, status)
            )
            
    print("\n--- STARTING ANOMALY DETECTION VERIFICATION ---")

    try:
        # 1. Tests check_error_rate_anomaly() with MOCK data:
        print("\n[1] Verifying check_error_rate_anomaly() above threshold...")
        res_err_high = check_error_rate_anomaly(window_hours=1, threshold_rate=0.25)
        print(f"    Returned: {res_err_high}")
        assert len(res_err_high) == 1
        assert res_err_high[0]["type"] == "error_rate"
        assert res_err_high[0]["error_rate"] == 0.3
        assert res_err_high[0]["error_count"] == 3
        assert res_err_high[0]["total_count"] == 10
        print("    PASS: Error rate anomaly detected correctly (30% > 25%).")

        # 2. Tests check_error_rate_anomaly() below threshold:
        print("\n[2] Verifying check_error_rate_anomaly() below threshold...")
        res_err_low = check_error_rate_anomaly(window_hours=1, threshold_rate=0.50)
        print(f"    Returned: {res_err_low}")
        assert len(res_err_low) == 0
        print("    PASS: No error rate anomaly detected below threshold (30% < 50%).")

        # 3. Tests check_latency_anomaly() with MOCK data:
        # Insert 10 traces in baseline window (30h ago) with latency 200
        # Insert 10 traces in current window (5h ago) with latency 600
        for i in range(10):
            t_id_base = f"trace-anom-lat-base-{i}-" + str(uuid.uuid4())
            lat_trace_ids.append(t_id_base)
            with conn:
                conn.execute(
                    "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (t_id_base, now - 30 * 3600, "openai", "gpt-4o", "{}", "{}", 200, "ok")
                )
            
            t_id_curr = f"trace-anom-lat-curr-{i}-" + str(uuid.uuid4())
            lat_trace_ids.append(t_id_curr)
            with conn:
                conn.execute(
                    "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (t_id_curr, now - 5 * 3600, "openai", "gpt-4o", "{}", "{}", 600, "ok")
                )
                
        print("\n[3] Verifying check_latency_anomaly() above threshold...")
        res_lat_high = check_latency_anomaly(window_hours=24, threshold_multiplier=2.0)
        print(f"    Returned: {res_lat_high}")
        assert len(res_lat_high) == 1
        assert res_lat_high[0]["type"] == "latency"
        assert res_lat_high[0]["current_median_ms"] == 600
        assert res_lat_high[0]["baseline_median_ms"] == 200
        print("    PASS: Latency anomaly detected correctly (600 > 200 * 2.0).")

        # 4. Tests check_latency_anomaly() below threshold:
        print("\n[4] Verifying check_latency_anomaly() below threshold...")
        res_lat_low = check_latency_anomaly(window_hours=24, threshold_multiplier=4.0)
        print(f"    Returned: {res_lat_low}")
        assert len(res_lat_low) == 0
        print("    PASS: No latency anomaly detected below threshold (600 < 200 * 4.0).")

        # 5. Tests deduplication in run_anomaly_checks():
        # Clear alert_log to start fresh
        with conn:
            conn.execute("DELETE FROM alert_log")
            
        print("\n[5] Verifying deduplication in run_anomaly_checks()...")
        fired_1 = run_anomaly_checks()
        print(f"    Fired on first run: {[a['type'] for a in fired_1]}")
        assert len(fired_1) >= 1  # Should find latency and/or error rate
        
        # Count alert log rows
        alerts_1 = len(get_alert_log())
        
        fired_2 = run_anomaly_checks()
        print(f"    Fired on second run: {fired_2}")
        assert len(fired_2) == 0  # Deduplication should prevent duplicate runs within 1h
        
        alerts_2 = len(get_alert_log())
        assert alerts_1 == alerts_2
        print(f"    Alert log row count first: {alerts_1}, second: {alerts_2}")
        print("    PASS: Deduplication works perfectly (no duplicate alerts logged).")

        # 6. Tests the REST endpoint via FastAPI TestClient
        print("\n[6] Verifying REST API endpoints via TestClient...")
        client = TestClient(app, base_url="http://localhost")
        
        resp_check = client.get("/api/anomalies/check")
        print(f"    GET /api/anomalies/check status: {resp_check.status_code}")
        assert resp_check.status_code == 200
        assert isinstance(resp_check.json(), list)
        
        resp_alerts = client.get("/api/alerts?alert_type=anomaly")
        print(f"    GET /api/alerts?alert_type=anomaly status: {resp_alerts.status_code}")
        assert resp_alerts.status_code == 200
        alerts_list = resp_alerts.json()
        assert len(alerts_list) >= 1
        assert alerts_list[0]["alert_type"] == "anomaly"
        
        print("    PASS: REST endpoints validated successfully.")

    finally:
        # Cleanup mock traces and alert logs
        with conn:
            all_mock_ids = err_trace_ids + lat_trace_ids
            if all_mock_ids:
                placeholders = ",".join("?" for _ in all_mock_ids)
                conn.execute(f"DELETE FROM traces WHERE id IN ({placeholders})", all_mock_ids)
            conn.execute("DELETE FROM alert_log")
        conn.close()

    print("\nALL ANOMALY DETECTION TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_anomalies_pipeline()
