import time
import uuid
import subprocess
import pytest
from fastapi.testclient import TestClient

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.server import app
from llm_inspector.retention import (
    get_retention_days, set_retention_days, purge_old_traces, run_retention_check
)

def test_retention_pipeline(auto_inspector):
    conn = get_connection()
    now = time.time()

    print("\n--- STARTING CONFIGURABLE RETENTION VERIFICATION ---")

    try:
        # 1. Confirms default retention_days is 90
        print("\n[1] Verifying default retention_days...")
        # Reset table value first
        with conn:
            conn.execute("DELETE FROM settings WHERE key = 'retention_days'")
        days = get_retention_days()
        print(f"    Default days: {days}")
        assert days == 90
        print("    PASS: Default retention_days is 90.")

        # 2. Sets retention_days=30 and confirms get_retention_days() returns 30
        print("\n[2] Verifying set_retention_days()...")
        set_retention_days(30)
        days = get_retention_days()
        print(f"    Updated days: {days}")
        assert days == 30
        print("    PASS: Retention days updated and retrieved successfully.")

        # 3. Tests purge_old_traces(dry_run=True) with retention=1
        # Insert trace 2 days old (now - 2 * 86400)
        trace_id = "trace-ret-old-" + str(uuid.uuid4())
        print(f"\n[3] Verifying purge_old_traces(dry_run=True) with trace_id={trace_id}...")
        with conn:
            conn.execute(
                "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (trace_id, now - 2 * 86400, "openai", "gpt-4", "{}", "{}", 100, "ok")
            )
            
        res_dry = purge_old_traces(dry_run=True, days_override=1)
        print(f"    Dry run result: {res_dry}")
        assert res_dry["deleted"] >= 1
        assert res_dry["dry_run"] is True
        
        # Check trace still exists
        exists = conn.execute("SELECT COUNT(*) FROM traces WHERE id = ?", (trace_id,)).fetchone()[0]
        assert exists == 1
        print("    PASS: Dry run computed deletion count without actual database mutation.")

        # 4. Tests purge_old_traces(dry_run=False) with retention=1 (checking cascade logic)
        # Create dataset and dataset_item referencing this trace, and an annotation
        print("\n[4] Verifying purge_old_traces(dry_run=False) cascade and nullification logic...")
        dataset_id = "dataset-ret-" + str(uuid.uuid4())
        item_id = "item-ret-" + str(uuid.uuid4())
        annotation_id = "annot-ret-" + str(uuid.uuid4())
        
        with conn:
            conn.execute(
                "INSERT INTO datasets (id, name, created_at) VALUES (?, ?, ?)",
                (dataset_id, f"Test Dataset {uuid.uuid4()}", "2026-07-10T12:00:00")
            )
            conn.execute(
                "INSERT INTO dataset_items (id, dataset_id, trace_id, input_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (item_id, dataset_id, trace_id, '{"input": "preserved"}', "2026-07-10T12:00:00")
            )
            conn.execute(
                "INSERT INTO annotations (id, trace_id, rating, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (annotation_id, trace_id, 1, "great", "2026-07-10", "2026-07-10")
            )
            
        # Run actual purge
        res_purge = purge_old_traces(dry_run=False, days_override=1)
        print(f"    Actual purge result: {res_purge}")
        assert res_purge["deleted"] >= 1
        assert res_purge["dry_run"] is False
        assert res_purge["cascaded"]["annotations"] >= 1
        
        # Check trace is deleted
        exists_trace = conn.execute("SELECT COUNT(*) FROM traces WHERE id = ?", (trace_id,)).fetchone()[0]
        assert exists_trace == 0
        print("    PASS: Trace deleted from DB.")
        
        # Check annotation is cascade deleted
        exists_annot = conn.execute("SELECT COUNT(*) FROM annotations WHERE id = ?", (annotation_id,)).fetchone()[0]
        assert exists_annot == 0
        print("    PASS: Annotation cascade-deleted.")
        
        # Check dataset item trace_id was NULLed but item is not deleted, input_json is still preserved
        item_row = conn.execute(
            "SELECT trace_id, input_json FROM dataset_items WHERE id = ?",
            (item_id,)
        ).fetchone()
        assert item_row is not None
        assert item_row[0] is None
        assert item_row[1] == '{"input": "preserved"}'
        print("    PASS: Dataset item trace_id nullified but frozen content preserved.")

        # 5. Tests retention=0 is a no-op
        print("\n[5] Verifying retention=0 is a no-op...")
        set_retention_days(0)
        res_noop = purge_old_traces()
        print(f"    Purge result with 0 retention: {res_noop}")
        assert res_noop["deleted"] == 0
        assert "keep forever" in res_noop["message"]
        print("    PASS: 0 days retention is a no-op keeping all traces.")

        # 6. Tests run_retention_check() deduplication
        print("\n[6] Verifying run_retention_check() deduplication...")
        with conn:
            conn.execute("DELETE FROM settings WHERE key = 'last_purge_at'")
        res_run_1 = run_retention_check()
        print(f"    First runner result: {res_run_1}")
        assert "skipped" not in res_run_1
        
        res_run_2 = run_retention_check()
        print(f"    Second runner result: {res_run_2}")
        assert res_run_2["skipped"] is True
        print("    PASS: Check runs once per hour (second call skipped).")

        # 7. Tests the CLI command
        print("\n[7] Verifying CLI purge command...")
        cli_proc = subprocess.run(
            ["python", "-m", "llm_inspector.cli", "purge", "--days", "1", "--dry-run", "--yes"],
            capture_output=True, text=True
        )
        print(f"    CLI output:\n{cli_proc.stdout}")
        assert cli_proc.returncode == 0
        assert "Dry run" in cli_proc.stdout
        print("    PASS: CLI command executed cleanly.")

        # 8. Tests REST endpoints via TestClient
        print("\n[8] Verifying REST API endpoints...")
        client = TestClient(app, base_url="http://localhost")
        
        resp_get = client.get("/api/settings/retention")
        assert resp_get.status_code == 200
        print(f"    GET /api/settings/retention: {resp_get.json()}")
        
        resp_post = client.post("/api/settings/retention", json={"retention_days": 60})
        assert resp_post.status_code == 200
        assert get_retention_days() == 60
        print("    POST /api/settings/retention: 200")
        
        resp_purge = client.post("/api/retention/purge", json={"dry_run": True})
        assert resp_purge.status_code == 200
        assert resp_purge.json()["dry_run"] is True
        print("    POST /api/retention/purge: 200")
        print("    PASS: REST endpoints validated successfully.")

    finally:
        # Cleanup
        with conn:
            conn.execute("DELETE FROM dataset_items WHERE id = ?", (item_id,))
            conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
            conn.execute("DELETE FROM settings WHERE key IN ('retention_days', 'last_purge_at')")
        conn.close()

    print("\nALL RETENTION TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_retention_pipeline()
