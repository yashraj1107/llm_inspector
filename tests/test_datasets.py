import sqlite3
import uuid
import time
import json
import pytest
from llm_inspector.storage import get_connection
from llm_inspector.datasets import (
    create_dataset, add_to_dataset, list_datasets, get_dataset, delete_dataset, set_expected_output
)

def test_dataset_pipeline():
    conn = get_connection()
    
    # Pre-test: Insert 2 dummy traces to ensure we have traces to snapshot
    trace_id1 = "test-trace-" + str(uuid.uuid4())
    trace_id2 = "test-trace-" + str(uuid.uuid4())
    
    input1_dict = {"messages": [{"role": "user", "content": "hello trace 1"}]}
    input2_dict = {"messages": [{"role": "user", "content": "hello trace 2"}]}
    
    with conn:
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id1, time.time(), "openai", "gpt-4o", json.dumps(input1_dict), '{"choices": []}', 100, "ok")
        )
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id2, time.time(), "openai", "gpt-4o", json.dumps(input2_dict), '{"choices": []}', 120, "ok")
        )
        
    print("\n[Prep] Inserted 2 mock traces.")
    
    # 1. Creates a dataset named "smoke_test"
    print("[1] Creating dataset 'smoke_test'...")
    dataset_info = create_dataset("smoke_test", "A dataset for smoke testing")
    assert dataset_info["name"] == "smoke_test"
    assert "dataset_id" in dataset_info
    print(f"    Created: {dataset_info}")
    
    # 2. Confirms it appears in list_datasets()
    print("[2] Listing datasets to confirm 'smoke_test' is present...")
    datasets_list = list_datasets()
    found = [d for d in datasets_list if d["name"] == "smoke_test"]
    assert len(found) == 1
    assert found[0]["description"] == "A dataset for smoke testing"
    assert found[0]["item_count"] == 0
    print("    Confirmed in list.")
    
    # 3. Adds 2 real traces from traces.db to it
    print("[3] Adding 2 traces to 'smoke_test'...")
    add_res = add_to_dataset("smoke_test", [trace_id1, trace_id2])
    assert add_res["added"] == 2
    assert add_res["skipped"] == 0
    print(f"    Add result: {add_res}")
    
    # 4. Confirms get_dataset("smoke_test") returns 2 items with frozen input_json matching the original traces
    print("[4] Querying 'smoke_test' details and matching input_json...")
    ds = get_dataset("smoke_test")
    assert len(ds["items"]) == 2
    
    item1 = [i for i in ds["items"] if i["trace_id"] == trace_id1][0]
    item2 = [i for i in ds["items"] if i["trace_id"] == trace_id2][0]
    
    assert item1["input_json"] == input1_dict
    assert item2["input_json"] == input2_dict
    assert item1["expected_output"] is None
    assert item2["expected_output"] is None
    print("    Confirmed: input_json matched original traces.")
    
    # 5. Sets expected_output on one item and confirms it persists
    print("[5] Setting expected output for item 1...")
    set_expected_output("smoke_test", item1["item_id"], "This is expected greeting response")
    
    ds_updated = get_dataset("smoke_test")
    item1_updated = [i for i in ds_updated["items"] if i["item_id"] == item1["item_id"]][0]
    assert item1_updated["expected_output"] == "This is expected greeting response"
    print("    Confirmed: expected_output persisted correctly.")
    
    # 6. Confirms the frozen input_json survives even if you manually delete the original trace row (proves isolation)
    print("[6] Deleting original trace row to test isolation...")
    with conn:
        conn.execute("DELETE FROM traces WHERE id = ?", (trace_id1,))
    
    # Verify trace is gone
    trace_check = conn.execute("SELECT 1 FROM traces WHERE id = ?", (trace_id1,)).fetchone()
    assert trace_check is None, "Original trace row was not deleted"
    
    # Verify dataset item still survives with the frozen input_json
    ds_isolated = get_dataset("smoke_test")
    item1_isolated = [i for i in ds_isolated["items"] if i["item_id"] == item1["item_id"]][0]
    assert item1_isolated["input_json"] == input1_dict
    print("    Confirmed: dataset item input_json survived deletion of original trace row (isolation verified!).")
    
    # 7. Deletes the dataset and confirms it's gone from list_datasets()
    print("[7] Deleting dataset 'smoke_test'...")
    delete_dataset("smoke_test")
    datasets_list_post = list_datasets()
    found_post = [d for d in datasets_list_post if d["name"] == "smoke_test"]
    assert len(found_post) == 0
    print("    Confirmed: dataset deleted and removed from listing.")
    
    # 8. Confirms ValueError on get_dataset("smoke_test") after deletion
    print("[8] Confirming get_dataset raises ValueError for deleted dataset...")
    with pytest.raises(ValueError) as excinfo:
        get_dataset("smoke_test")
    assert "not found" in str(excinfo.value)
    print("    Confirmed: ValueError raised correctly.")
    
    # Cleanup dummy trace 2 and dataset tables
    with conn:
        conn.execute("DELETE FROM traces WHERE id = ?", (trace_id2,))
        
    print("\nALL 8 CHECKS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_dataset_pipeline()
