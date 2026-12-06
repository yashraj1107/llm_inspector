import time
import uuid
import json
import sqlite3
import pytest
from dotenv import load_dotenv

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.datasets import create_dataset, add_to_dataset, set_expected_output, get_dataset
from llm_inspector.evals import run_eval, compare_eval_runs, run_regression

load_dotenv()

def test_regression_pipeline(auto_inspector):
    conn = get_connection()

    # ───────────────────────────────────────────────────────────────────────
    # 1. Create a dataset with 2 items
    # ───────────────────────────────────────────────────────────────────────
    print("\n[1] Creating dataset with 2 items...")
    trace_id1 = "trace-reg-" + str(uuid.uuid4())
    trace_id2 = "trace-reg-" + str(uuid.uuid4())
    
    input1 = {"messages": [{"role": "user", "content": "Reply with exactly one word: What is the capital of Germany?"}]}
    input2 = {"messages": [{"role": "user", "content": "Reply with exactly one word: What is the capital of Italy?"}]}
    
    with conn:
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id1, time.time(), "openai", "deepseek-chat", json.dumps(input1), '{"choices": []}', 100, "ok")
        )
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (trace_id2, time.time(), "openai", "deepseek-chat", json.dumps(input2), '{"choices": []}', 120, "ok")
        )
        
    ds_name = "reg_smoke_ds_" + str(uuid.uuid4())[:8]
    create_dataset(ds_name, "Regression test eval dataset")
    add_to_dataset(ds_name, [trace_id1, trace_id2])
    
    ds = get_dataset(ds_name)
    item1_id = [i for i in ds["items"] if i["trace_id"] == trace_id1][0]["item_id"]
    item2_id = [i for i in ds["items"] if i["trace_id"] == trace_id2][0]["item_id"]
    
    set_expected_output(ds_name, item1_id, "Berlin")
    set_expected_output(ds_name, item2_id, "Rome")
    print("    PASS: Dataset created and items populated.")

    # ───────────────────────────────────────────────────────────────────────
    # 2. Run BASELINE eval
    # ───────────────────────────────────────────────────────────────────────
    def fake_llm_call(provider, model, input_json):
        text = json.dumps(input_json)
        return "Berlin" if "Germany" in text else "Rome"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("llm_inspector.evals._make_llm_call", fake_llm_call)
        print("\n[2] Running BASELINE eval...")
        baseline_summary = run_eval(
            dataset_name=ds_name,
            scorer="contains",
            model="deepseek-chat",
            provider="deepseek",
            run_name="Baseline Run"
        )
        print(f"    Baseline summary: {baseline_summary}")
        assert baseline_summary["total"] == 2
        assert baseline_summary["passed"] == 2
        assert "eval_run_id" in baseline_summary
        assert baseline_summary["pass_rate"] == 1.0
        print("    PASS: Baseline eval finished.")

        # ───────────────────────────────────────────────────────────────────
        # 3. Run REGRESSION eval
        # ───────────────────────────────────────────────────────────────────
        print("\n[3] Running REGRESSION eval...")
        regression_report = run_regression(
            dataset_name=ds_name,
            baseline_run_id=baseline_summary["eval_run_id"],
            scorer="contains",
            model="deepseek-chat",
            provider="deepseek",
            run_name="Regression Run"
        )
        print(f"    Regression report: {regression_report}")
        assert regression_report["baseline_run_id"] == baseline_summary["eval_run_id"]
        assert "new_run_id" in regression_report
        assert regression_report["new_pass_rate"] == 1.0
        assert regression_report["regressed"] is False
    print("    PASS: Regression run completed with no regression detected.")

    # ───────────────────────────────────────────────────────────────────────
    # 4. Directly test compare_eval_runs() with MOCK data
    # ───────────────────────────────────────────────────────────────────────
    print("\n[4] Testing compare_eval_runs() directly with mock data...")
    mock_dataset_id = str(uuid.uuid4())
    mock_dataset_name = "mock_ds_" + str(uuid.uuid4())[:8]
    
    # Save mock dataset name
    with conn:
        conn.execute("INSERT INTO datasets (id, name, created_at) VALUES (?, ?, ?)", (mock_dataset_id, mock_dataset_name, "2026-07-08T00:00:00"))

    # Baseline: items: item_a (pass), item_b (pass)
    base_run_id = "run-base-" + str(uuid.uuid4())
    # New run:  items: item_a (pass), item_b (fail)
    new_run_id = "run-new-" + str(uuid.uuid4())

    with conn:
        conn.execute(
            "INSERT INTO eval_runs (id, dataset_id, name, model, provider, status, started_at, total_items, passed_items, failed_items) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (base_run_id, mock_dataset_id, "Mock Baseline", "gpt-4", "openai", "complete", "2026-07-08T00:00:00", 2, 2, 0)
        )
        conn.execute(
            "INSERT INTO eval_runs (id, dataset_id, name, model, provider, status, started_at, total_items, passed_items, failed_items, baseline_run_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_run_id, mock_dataset_id, "Mock New", "gpt-4", "openai", "complete", "2026-07-08T00:01:00", 2, 1, 1, base_run_id)
        )
        
        # Results for baseline
        conn.execute(
            "INSERT INTO eval_results (id, eval_run_id, item_id, scorer_type, score, passed, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), base_run_id, "item_a", "exact_match", 1.0, 1, "2026-07-08T00:00:00")
        )
        conn.execute(
            "INSERT INTO eval_results (id, eval_run_id, item_id, scorer_type, score, passed, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), base_run_id, "item_b", "exact_match", 1.0, 1, "2026-07-08T00:00:00")
        )
        
        # Results for new run
        conn.execute(
            "INSERT INTO eval_results (id, eval_run_id, item_id, scorer_type, score, passed, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), new_run_id, "item_a", "exact_match", 1.0, 1, "2026-07-08T00:01:00")
        )
        conn.execute(
            "INSERT INTO eval_results (id, eval_run_id, item_id, scorer_type, score, passed, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), new_run_id, "item_b", "exact_match", 0.0, 0, "2026-07-08T00:01:00")
        )

    mock_report = compare_eval_runs(base_run_id, new_run_id)
    print(f"    Mock comparison report: {mock_report}")
    
    assert mock_report["baseline_run_id"] == base_run_id
    assert mock_report["new_run_id"] == new_run_id
    assert mock_report["dataset_name"] == mock_dataset_name
    assert mock_report["baseline_pass_rate"] == 1.0
    assert mock_report["new_pass_rate"] == 0.5
    assert mock_report["delta"] == -0.5
    assert mock_report["regressed"] is True
    
    items = {item["item_id"]: item for item in mock_report["items"]}
    assert items["item_a"]["status"] == "same_pass"
    assert items["item_b"]["status"] == "regression"
    print("    PASS: compare_eval_runs() mocked regression assertions passed.")

    # ───────────────────────────────────────────────────────────────────────
    # 5. Confirm ValueError when comparing runs from different datasets
    # ───────────────────────────────────────────────────────────────────────
    print("\n[5] Verifying dataset mismatch checks...")
    mock_dataset_id_other = str(uuid.uuid4())
    mock_dataset_name_other = "mock_ds_other_" + str(uuid.uuid4())[:8]
    
    with conn:
        conn.execute("INSERT INTO datasets (id, name, created_at) VALUES (?, ?, ?)", (mock_dataset_id_other, mock_dataset_name_other, "2026-07-08T00:00:00"))
        
    other_run_id = "run-other-" + str(uuid.uuid4())
    with conn:
        conn.execute(
            "INSERT INTO eval_runs (id, dataset_id, name, model, provider, status, started_at, total_items, passed_items, failed_items) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (other_run_id, mock_dataset_id_other, "Mock Other", "gpt-4", "openai", "complete", "2026-07-08T00:00:00", 2, 2, 0)
        )

    try:
        compare_eval_runs(base_run_id, other_run_id)
        assert False, "Expected ValueError on dataset mismatch, but none was raised."
    except ValueError as e:
        print(f"    Expected ValueError captured: {e}")
        assert "Cannot compare runs from different datasets" in str(e)
        
    print("    PASS: Dataset mismatch ValueError verified.")

    # Cleanup
    with conn:
        conn.execute("DELETE FROM traces WHERE id = ?", (trace_id1,))
        conn.execute("DELETE FROM traces WHERE id = ?", (trace_id2,))
        conn.execute("DELETE FROM eval_results WHERE eval_run_id = ?", (baseline_summary["eval_run_id"],))
        conn.execute("DELETE FROM eval_runs WHERE id = ?", (baseline_summary["eval_run_id"],))
        conn.execute("DELETE FROM eval_results WHERE eval_run_id = ?", (regression_report["new_run_id"],))
        conn.execute("DELETE FROM eval_runs WHERE id = ?", (regression_report["new_run_id"],))
        conn.execute("DELETE FROM eval_results WHERE eval_run_id = ?", (base_run_id,))
        conn.execute("DELETE FROM eval_runs WHERE id = ?", (base_run_id,))
        conn.execute("DELETE FROM eval_results WHERE eval_run_id = ?", (new_run_id,))
        conn.execute("DELETE FROM eval_runs WHERE id = ?", (new_run_id,))
        conn.execute("DELETE FROM eval_runs WHERE id = ?", (other_run_id,))
        conn.execute("DELETE FROM datasets WHERE id = ?", (mock_dataset_id,))
        conn.execute("DELETE FROM datasets WHERE id = ?", (mock_dataset_id_other,))
        
    print("\nALL REGRESSION TESTS PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    test_regression_pipeline()
