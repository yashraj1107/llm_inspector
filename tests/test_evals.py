import json
import sqlite3
import time
import uuid
from unittest.mock import MagicMock, patch

import pytest
from dotenv import load_dotenv

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.datasets import create_dataset, add_to_dataset, set_expected_output, get_dataset
from llm_inspector.evals import (
    score_exact_match, score_contains, score_regex, score_llm_judge, run_eval
)

load_dotenv()

def test_scorers(auto_inspector):
    print("\n[1] Testing score_exact_match directly...")
    res = score_exact_match("Hello world", "hello world ")
    assert res["passed"] is True, f"Expected True, got {res}"
    res = score_exact_match("Hello world", "Goodbye")
    assert res["passed"] is False, f"Expected False, got {res}"
    print("    PASS: score_exact_match tests passed.")

    print("\n[2] Testing score_contains directly...")
    res = score_contains("The capital of France is Paris", "Paris")
    assert res["passed"] is True, f"Expected True, got {res}"
    res = score_contains("The capital of France is Paris", "London")
    assert res["passed"] is False, f"Expected False, got {res}"
    print("    PASS: score_contains tests passed.")

    print("\n[3] Testing score_regex directly...")
    res = score_regex("Order #12345 confirmed", r"\d{5}")
    assert res["passed"] is True, f"Expected True, got {res}"
    res = score_regex("No numbers here", r"\d{5}")
    assert res["passed"] is False, f"Expected False, got {res}"
    res = score_regex("test", r"[invalid")
    assert res["passed"] is False
    assert "Invalid regex" in res["rationale"]
    print("    PASS: score_regex tests passed.")

def test_score_llm_judge_mocked(auto_inspector):
    pytest.importorskip("openai")
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_message = MagicMock()
    mock_message.content = '{"score": 0.9, "passed": true, "rationale": "Good answer"}'
    mock_choice = MagicMock()
    mock_choice.message = mock_message
    mock_response.choices = [mock_choice]
    mock_client.chat.completions.create.return_value = mock_response

    with patch("openai.OpenAI", return_value=mock_client):
        res = score_llm_judge("actual reply", "expected reply", rubric="test rubric", model="gpt-4o", provider="openai")
        assert res["score"] == 0.9
        assert res["passed"] is True
        assert res["rationale"] == "Good answer"
    print("    PASS: score_llm_judge mock tests passed.")

def test_run_eval_mocked(auto_inspector):
    print("\n[5] Testing run_eval end-to-end with mocked LLM call...")
    conn = get_connection()
    
    # 1. Insert 2 mock traces into traces.db
    trace_id1 = "trace-eval-" + str(uuid.uuid4())
    trace_id2 = "trace-eval-" + str(uuid.uuid4())
    
    input1 = {"messages": [{"role": "user", "content": "Reply with exactly one word: What is the capital of France?"}]}
    input2 = {"messages": [{"role": "user", "content": "Reply with exactly one word: What is the capital of Spain?"}]}
    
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
        
    # 2. Create dataset
    ds_name = "eval_smoke_ds_" + str(uuid.uuid4())[:8]
    create_dataset(ds_name, "Smoke test eval dataset")
    add_to_dataset(ds_name, [trace_id1, trace_id2])
    
    # Set expected output
    ds = get_dataset(ds_name)
    item1_id = [i for i in ds["items"] if i["trace_id"] == trace_id1][0]["item_id"]
    item2_id = [i for i in ds["items"] if i["trace_id"] == trace_id2][0]["item_id"]
    
    set_expected_output(ds_name, item1_id, "Paris")
    set_expected_output(ds_name, item2_id, "Madrid")
    
    def fake_llm_call(provider, model, input_json):
        text = json.dumps(input_json)
        return "Paris" if "France" in text else "Madrid"

    # 3. Execute run_eval using contains scorer
    with patch("llm_inspector.evals._make_llm_call", side_effect=fake_llm_call):
        summary = run_eval(ds_name, scorer="contains", model="deepseek-chat", provider="deepseek")
    print(f"    Summary returned by run_eval: {summary}")
    
    # Assert return values
    assert summary["total"] == 2
    assert summary["passed"] == 2
    assert summary["pass_rate"] == 1.0
    assert "eval_run_id" in summary
    
    # 4. Confirm eval_run row exists in DB with status="complete"
    run_row = conn.execute(
        "SELECT id, dataset_id, status, total_items, passed_items, failed_items FROM eval_runs WHERE id = ?",
        (summary["eval_run_id"],)
    ).fetchone()
    
    print(f"    DB eval_run row: {run_row}")
    assert run_row is not None
    assert run_row[2] == "complete"
    assert run_row[3] == 2
    
    # Confirm eval_results rows exist
    results = conn.execute(
        "SELECT id, eval_run_id, item_id, passed, score, rationale FROM eval_results WHERE eval_run_id = ?",
        (summary["eval_run_id"],)
    ).fetchall()
    
    print(f"    DB eval_results rows: {results}")
    assert len(results) == 2
    
    # Cleanup
    with conn:
        conn.execute("DELETE FROM traces WHERE id = ?", (trace_id1,))
        conn.execute("DELETE FROM traces WHERE id = ?", (trace_id2,))
        conn.execute("DELETE FROM eval_results WHERE eval_run_id = ?", (summary["eval_run_id"],))
        conn.execute("DELETE FROM eval_runs WHERE id = ?", (summary["eval_run_id"],))
        
    print("\nALL EVAL PIEPLINE TESTS PASSED SUCCESSFULLY!")


def test_run_eval_reports_errors_and_first_error(auto_inspector):
    from fastapi.testclient import TestClient
    from llm_inspector.server import app

    conn = get_connection()
    trace_id = "trace-eval-err-" + str(uuid.uuid4())
    with conn:
        conn.execute(
            "INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trace_id,
                time.time(),
                "openai",
                "gpt-4o-mini",
                json.dumps({"messages": [{"role": "user", "content": "hi"}]}),
                "{}",
                100,
                "ok",
            ),
        )

    ds_name = "eval_err_ds_" + str(uuid.uuid4())[:8]
    create_dataset(ds_name, "Eval error reporting dataset")
    add_to_dataset(ds_name, [trace_id])
    ds = get_dataset(ds_name)
    set_expected_output(ds_name, ds["items"][0]["item_id"], "Paris")

    with patch("llm_inspector.evals._make_llm_call", side_effect=RuntimeError("API quota exceeded")):
        summary = run_eval(ds_name, scorer="contains", model="gpt-4o-mini", provider="openai")

    assert summary["total"] == 1
    assert summary["passed"] == 0
    assert summary["failed"] == 1
    assert summary["pass_rate"] == 0.0
    assert summary["errors"] == 1
    assert summary["first_error"] == "API quota exceeded"

    client = TestClient(app, base_url="http://localhost")
    resp = client.get(f"/api/evals/{summary['eval_run_id']}")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["errors"] == 1
    assert payload["first_error"] == "API quota exceeded"

if __name__ == "__main__":
    pytest.main([__file__])
