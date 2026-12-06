import time
import uuid
import pytest
from fastapi.testclient import TestClient

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.server import app
from llm_inspector.attribution import (
    get_cost_by_user, get_cost_by_tag, get_cost_by_provider, get_cost_timeline
)

def test_attribution_pipeline(auto_inspector):
    conn = get_connection()
    
    # 0. Set up model pricing
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO model_pricing (model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified) "
            "VALUES (?, ?, ?, ?, ?)",
            ("deepseek-chat", "deepseek", 0.002, 0.008, "2026-07-08T12:00:00")
        )
        
    alice_traces = []
    bob_traces = []
    demo_traces = []
    
    # Insert 3 traces for user_alice: deepseek-chat, prompt=100, completion=50, tag="billing"
    # Cost per trace: (100/1000 * 0.002) + (50/1000 * 0.008) = 0.0002 + 0.0004 = 0.0006
    # Total Alice cost: 3 * 0.0006 = 0.0018
    for _ in range(3):
        t_id = "trace-attr-alice-" + str(uuid.uuid4())
        alice_traces.append(t_id)
        with conn:
            conn.execute(
                "INSERT INTO traces (id, timestamp, provider, model, prompt_tokens, completion_tokens, user_id, tags, request_json, response_json, latency_ms, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (t_id, time.time(), "deepseek", "deepseek-chat", 100, 50, "user_alice", "billing", "{}", "{}", 100, "ok")
            )
            
    # Insert 2 traces for user_bob: deepseek-chat, prompt=200, completion=100, tag="checkout,billing"
    # Cost per trace: (200/1000 * 0.002) + (100/1000 * 0.008) = 0.0004 + 0.0008 = 0.0012
    # Total Bob cost: 2 * 0.0012 = 0.0024
    for _ in range(2):
        t_id = "trace-attr-bob-" + str(uuid.uuid4())
        bob_traces.append(t_id)
        with conn:
            conn.execute(
                "INSERT INTO traces (id, timestamp, provider, model, prompt_tokens, completion_tokens, user_id, tags, request_json, response_json, latency_ms, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (t_id, time.time(), "deepseek", "deepseek-chat", 200, 100, "user_bob", "checkout,billing", "{}", "{}", 100, "ok")
            )
            
    # Insert 1 trace with demo tag (which should be excluded)
    t_id_demo = "trace-attr-demo-" + str(uuid.uuid4())
    demo_traces.append(t_id_demo)
    with conn:
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, prompt_tokens, completion_tokens, user_id, tags, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (t_id_demo, time.time(), "deepseek", "deepseek-chat", 50, 50, "user_demo", "demo", "{}", "{}", 100, "ok")
        )

    print("\n--- STARTING COST ATTRIBUTION VERIFICATION ---")

    try:
        # 1. Calls get_cost_by_user()
        print("\n[1] Verifying get_cost_by_user()...")
        users = get_cost_by_user(period="all_time")
        print(f"    get_cost_by_user() returned: {users}")
        
        alice = next(u for u in users if u["user_id"] == "user_alice")
        bob = next(u for u in users if u["user_id"] == "user_bob")
        
        assert alice["trace_count"] == 3
        assert bob["trace_count"] == 2
        # Mathematically assert Bob cost (0.0024) > Alice cost (0.0018)
        print(f"    Alice Cost: {alice['total_cost']}, Bob Cost: {bob['total_cost']}")
        assert alice["total_cost"] < bob["total_cost"]
        print("    PASS: User-level cost rollups calculated correctly.")

        # 2. Calls get_cost_by_tag()
        print("\n[2] Verifying get_cost_by_tag()...")
        tags = get_cost_by_tag(period="all_time")
        print(f"    get_cost_by_tag() returned: {tags}")
        
        billing = next(t for t in tags if t["tag"] == "billing")
        checkout = next(t for t in tags if t["tag"] == "checkout")
        
        assert billing["trace_count"] == 5  # 3 from alice + 2 from bob
        assert checkout["trace_count"] == 2  # 2 from bob
        # billing cost: 0.0042, checkout cost: 0.0024
        print(f"    Billing Cost: {billing['total_cost']}, Checkout Cost: {checkout['total_cost']}")
        assert billing["total_cost"] > checkout["total_cost"]
        # Make sure "demo" tag does not appear
        assert not any(t["tag"] == "demo" for t in tags)
        print("    PASS: Tag-level cost rollups and 'demo' exclusion verified.")

        # 3. Calls get_cost_by_provider()
        print("\n[3] Verifying get_cost_by_provider()...")
        providers = get_cost_by_provider(period="all_time")
        print(f"    get_cost_by_provider() returned: {providers}")
        deepseek = next(p for p in providers if p["provider"] == "deepseek")
        assert deepseek["trace_count"] >= 5
        print("    PASS: Provider rollups correct.")

        # 4. Calls get_cost_timeline()
        print("\n[4] Verifying get_cost_timeline()...")
        timeline = get_cost_timeline(period="all_time", granularity="day")
        print(f"    get_cost_timeline() returned length: {len(timeline)}")
        assert len(timeline) > 0
        assert any(t["total_cost"] > 0 for t in timeline)
        
        # Verify ordered oldest first
        buckets = [t["bucket"] for t in timeline]
        assert buckets == sorted(buckets)
        print("    PASS: Timeline aggregations ordered oldest-first.")

        # 5. Tests REST endpoints via FastAPI TestClient
        print("\n[5] Verifying REST API endpoints via TestClient...")
        client = TestClient(app, base_url="http://localhost")
        
        resp_users = client.get("/api/attribution/users?period=all_time")
        assert resp_users.status_code == 200
        assert any(u["user_id"] == "user_alice" for u in resp_users.json())
        
        resp_tags = client.get("/api/attribution/tags?period=all_time")
        assert resp_tags.status_code == 200
        assert any(t["tag"] == "billing" for t in resp_tags.json())
        
        resp_providers = client.get("/api/attribution/providers?period=all_time")
        assert resp_providers.status_code == 200
        assert any(p["provider"] == "deepseek" for p in resp_providers.json())
        
        resp_timeline = client.get("/api/attribution/timeline?period=week&granularity=day")
        assert resp_timeline.status_code == 200
        assert isinstance(resp_timeline.json(), list)
        
        print("    PASS: All API endpoints returned 200 and valid JSON lists.")

    finally:
        # Cleanup
        with conn:
            all_ids = alice_traces + bob_traces + demo_traces
            placeholders = ",".join("?" for _ in all_ids)
            conn.execute(f"DELETE FROM traces WHERE id IN ({placeholders})", all_ids)
        conn.close()

    print("\nALL COST ATTRIBUTION TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_attribution_pipeline()
