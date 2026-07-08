import time
import uuid
import pytest
from unittest.mock import patch, MagicMock

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.budgets import (
    set_budget, get_budgets, check_budgets, get_alert_log, acknowledge_alert, delete_budget
)

llm_inspector.auto()

def test_budgets_pipeline():
    conn = get_connection()
    
    # 0. Set up model pricing and mock traces to ensure cost > 0
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO model_pricing (model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified) "
            "VALUES (?, ?, ?, ?, ?)",
            ("gpt-4o", "openai", 0.005, 0.015, "2026-07-08T12:00:00")
        )
        conn.execute(
            "INSERT OR REPLACE INTO model_pricing (model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified) "
            "VALUES (?, ?, ?, ?, ?)",
            ("deepseek-chat", "deepseek", 0.002, 0.008, "2026-07-08T12:00:00")
        )
        
    trace_id_1 = "trace-budget-t1-" + str(uuid.uuid4())
    trace_id_2 = "trace-budget-t2-" + str(uuid.uuid4())
    
    with conn:
        # GPT-4o trace cost: $0.02
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, prompt_tokens, completion_tokens, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id_1, time.time(), "openai", "gpt-4o", 1000, 1000, "{}", "{}", 200, "ok")
        )
        # Deepseek trace cost: $0.01
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, prompt_tokens, completion_tokens, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id_2, time.time(), "deepseek", "deepseek-chat", 1000, 1000, "{}", "{}", 200, "ok")
        )

    print("\n--- STARTING CONFIGURABLE BUDGETS VERIFICATION ---")

    try:
        # 1. Sets a global budget of $0.001 for period="all_time"
        print("\n[1] Setting global budget of $0.001...")
        b1 = set_budget(scope_type="global", threshold=0.001, period="all_time")
        assert b1["scope_type"] == "global"
        assert b1["threshold"] == 0.001
        
        all_budgets = get_budgets()
        print(f"    get_budgets() output: {all_budgets}")
        global_b = next(b for b in all_budgets if b["scope_type"] == "global")
        assert global_b["utilization"] > 0
        assert global_b["current_spend"] >= 0.03  # $0.02 from openai + $0.01 from deepseek
        assert global_b["exceeded"] is True
        print("    PASS: Global budget created, spend calculated, and limit exceeded.")

        # 2. Sets a provider-scoped budget for "deepseek", $0.001, period="all_time"
        print("\n[2] Setting provider-scoped budget for 'deepseek' of $0.001...")
        b2 = set_budget(scope_type="provider", threshold=0.001, period="all_time", scope_value="deepseek")
        assert b2["scope_type"] == "provider"
        assert b2["scope_value"] == "deepseek"
        
        all_budgets = get_budgets()
        deepseek_b = next(b for b in all_budgets if b["scope_type"] == "provider" and b["scope_value"] == "deepseek")
        assert deepseek_b["current_spend"] >= 0.01
        assert deepseek_b["exceeded"] is True
        print("    PASS: Provider-scoped budget set correctly.")

        # 3. Calls check_budgets() directly and confirms it returns at least one exceeded budget
        print("\n[3] Calling check_budgets() directly...")
        fired = check_budgets()
        print(f"    check_budgets() returned: {[f['scope_type'] for f in fired]}")
        assert len(fired) >= 1
        print("    PASS: Exceeded budgets detected.")

        # 4. Confirms an alert_log row was created for the exceeded budget
        print("\n[4] Checking alert_log...")
        alerts = get_alert_log()
        print(f"    Recent alerts count: {len(alerts)}")
        for a in alerts:
            print(f"    - Alert Msg: {a['message']}, Acknowledged: {a['acknowledged']}")
        assert len(alerts) >= 1
        assert any(not a["acknowledged"] for a in alerts)
        print("    PASS: Alert log populated.")

        # 5. Calls check_budgets() AGAIN immediately — confirms it does NOT fire a duplicate alert
        print("\n[5] Calling check_budgets() again immediately to verify de-duplication...")
        fired_again = check_budgets()
        print(f"    check_budgets() returned on second call: {fired_again}")
        assert len(fired_again) == 0
        print("    PASS: De-duplication check working perfectly (no duplicate alerts).")

        # 6. Acknowledges the alert and confirms acknowledged=1 in get_alert_log()
        print("\n[6] Acknowledging alert...")
        alert_id_to_ack = alerts[0]["alert_id"]
        acknowledge_alert(alert_id_to_ack)
        
        alerts_after_ack = get_alert_log()
        target_alert = next(a for a in alerts_after_ack if a["alert_id"] == alert_id_to_ack)
        assert target_alert["acknowledged"] is True
        print("    PASS: Alert acknowledged successfully.")

        # 7. Tests _fire_notification with a mock webhook URL via unittest.mock
        print("\n[7] Testing _fire_notification with mock webhook...")
        from llm_inspector.budgets import _fire_notification
        
        mock_budget = {
            "budget_id": "mock-budget-id",
            "scope_type": "global",
            "scope_value": None,
            "threshold": 0.001,
            "period": "all_time",
            "notify_webhook": "http://mock-webhook-url.local",
            "notify_slack": "https://hooks.slack.com/mock-slack-url"
        }
        
        with patch("urllib.request.urlopen") as mock_urlopen:
            _fire_notification(mock_budget, current_spend=0.035)
            # URL open should be called twice (once for webhook, once for Slack)
            print(f"    urlopen call count: {mock_urlopen.call_count}")
            assert mock_urlopen.call_count == 2
            
            # Verify request headers and payloads
            first_call_args = mock_urlopen.call_args_list[0][0][0]
            assert first_call_args.full_url == "http://mock-webhook-url.local"
            assert first_call_args.headers["Content-type"] == "application/json"
            
            second_call_args = mock_urlopen.call_args_list[1][0][0]
            assert second_call_args.full_url == "https://hooks.slack.com/mock-slack-url"
            print("    PASS: _fire_notification triggered correct request parameters.")

        # 8. Deletes both budgets and confirms get_budgets() is empty
        print("\n[8] Deleting budgets...")
        delete_budget(b1["budget_id"])
        delete_budget(b2["budget_id"])
        
        budgets_end = get_budgets()
        print(f"    get_budgets() after deletion: {budgets_end}")
        assert len(budgets_end) == 0
        print("    PASS: Budgets deleted successfully.")

    finally:
        # Cleanup
        with conn:
            conn.execute("DELETE FROM alert_log")
            conn.execute("DELETE FROM budgets")
            conn.execute("DELETE FROM traces WHERE id IN (?, ?)", (trace_id_1, trace_id_2))
        conn.close()

    print("\nALL CONFIGURABLE BUDGETS TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_budgets_pipeline()
