"""
evals.py — Scorer functions, judge interface, and eval run orchestrator.
"""

import re
import json
import uuid
import time
from llm_inspector._time import utcnow_naive
from llm_inspector.storage import get_connection
from llm_inspector.datasets import get_dataset

# ---- Scorers ----

def score_exact_match(actual: str, expected: str) -> dict:
    """
    Returns {"score": 1.0, "passed": True, "rationale": "..."}
    if actual.strip() == expected.strip(), else score=0.0/passed=False.
    Case-insensitive comparison.
    """
    if expected is None:
        return {"score": 1.0, "passed": True, "rationale": "Expected output is None - passed trivially."}
    
    act_clean = actual.strip().lower()
    exp_clean = expected.strip().lower()
    if act_clean == exp_clean:
        return {"score": 1.0, "passed": True, "rationale": "Exact match (case-insensitive)."}
    else:
        return {"score": 0.0, "passed": False, "rationale": f"Expected: '{expected}', Got: '{actual}'."}

def score_contains(actual: str, expected: str) -> dict:
    """
    Returns passed=True if expected is a substring of actual (case-insensitive).
    """
    if expected is None:
        return {"score": 1.0, "passed": True, "rationale": "Expected output is None - passed trivially."}
        
    if expected.strip().lower() in actual.strip().lower():
        return {"score": 1.0, "passed": True, "rationale": f"Actual contains expected substring: '{expected}'."}
    else:
        return {"score": 0.0, "passed": False, "rationale": f"Actual does not contain expected substring: '{expected}'."}

def score_regex(actual: str, pattern: str) -> dict:
    """
    expected here is a regex pattern string.
    Returns passed=True if re.search(pattern, actual) matches.
    """
    if pattern is None or not pattern.strip():
        return {"score": 1.0, "passed": True, "rationale": "Regex pattern is empty - passed trivially."}
        
    try:
        if re.search(pattern, actual):
            return {"score": 1.0, "passed": True, "rationale": f"Regex pattern '{pattern}' matched."}
        else:
            return {"score": 0.0, "passed": False, "rationale": f"Regex pattern '{pattern}' did not match actual."}
    except Exception as e:
        return {"score": 0.0, "passed": False, "rationale": f"Invalid regex pattern: {str(e)}"}

def score_llm_judge(actual: str, 
                    expected: str,
                    rubric: str = None,
                    model: str = "deepseek-chat",
                    provider: str = "deepseek") -> dict:
    """
    Send (actual, expected, rubric) to an LLM and ask it to score.
    """
    system_prompt = "You are an evaluation judge. Score the response strictly."
    user_prompt = (
        f"Expected output: {expected}\n"
        f"Actual output: {actual}\n"
        f"Rubric: {rubric or 'Does the actual response correctly answer the same question as the expected output?'}\n\n"
        "Reply with ONLY a JSON object:\n"
        "{\"score\": <0.0-1.0>, \"passed\": <true/false>, \"rationale\": \"<one sentence>\"}"
    )
    
    from llm_inspector.config import get_provider_credentials
    import openai
    
    creds = get_provider_credentials(provider)
    api_key = creds["api_key"]
    base_url = creds["base_url"] or "https://api.deepseek.com"
    
    try:
        client = openai.OpenAI(api_key=api_key or "custom", base_url=base_url)
        res = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0
        )
        completion_text = res.choices[0].message.content
        
        # Clean up possible markdown wrappers
        text_clean = completion_text.strip()
        if text_clean.startswith("```json"):
            text_clean = text_clean[7:]
        if text_clean.endswith("```"):
            text_clean = text_clean[:-3]
            
        parsed = json.loads(text_clean.strip())
        score = float(parsed.get("score", 0.0))
        passed = bool(parsed.get("passed", False))
        rationale = str(parsed.get("rationale", ""))
        return {"score": score, "passed": passed, "rationale": rationale}
    except Exception as e:
        return {
            "score": 0.0,
            "passed": False,
            "rationale": f"Judge response unparseable: {str(e)}."
        }

# ---- Orchestrator Helpers ----

def _make_llm_call(provider: str, model: str, input_json: dict) -> str:
    from llm_inspector.config import get_provider_credentials
    creds = get_provider_credentials(provider)

    kwargs = dict(input_json)
    kwargs.pop("stream", None)
    kwargs.pop("stream_options", None)
    kwargs["model"] = model

    # Reconstruct messages/contents format if switching providers
    if provider == "openai" or provider == "deepseek" or provider == "azure_openai" or provider == "cohere" or provider == "anthropic":
        if "contents" in kwargs and "messages" not in kwargs:
            kwargs["messages"] = kwargs.pop("contents")
    elif provider == "gemini":
        if "messages" in kwargs and "contents" not in kwargs:
            kwargs["contents"] = kwargs.pop("messages")

    if provider == "openai":
        import openai
        api_key = creds["api_key"]
        client = openai.OpenAI(api_key=api_key or "custom")
        res = client.chat.completions.create(**kwargs)
        return res.choices[0].message.content

    elif provider == "deepseek":
        import openai
        deepseek_key = creds["api_key"]
        base_url = creds["base_url"] or "https://api.deepseek.com"
        client = openai.OpenAI(api_key=deepseek_key, base_url=base_url)
        res = client.chat.completions.create(**kwargs)
        return res.choices[0].message.content

    elif provider == "anthropic":
        import anthropic
        api_key = creds["api_key"]
        client = anthropic.Anthropic(api_key=api_key)
        res = client.messages.create(**kwargs)
        return res.content[0].text

    elif provider == "gemini":
        import google.genai
        api_key = creds["api_key"]
        client = google.genai.Client(api_key=api_key)
        res = client.models.generate_content(**kwargs)
        return res.text

    elif provider == "azure_openai":
        from openai import AzureOpenAI
        api_key = creds["api_key"]
        endpoint = creds["base_url"]
        client = AzureOpenAI(
            api_key=api_key,
            azure_endpoint=endpoint,
            api_version=creds.get("api_version", "2024-02-01")
        )
        res = client.chat.completions.create(**kwargs)
        return res.choices[0].message.content

    elif provider == "cohere":
        import cohere as cohere_sdk
        api_key = creds["api_key"]
        client = cohere_sdk.ClientV2(api_key=api_key)
        res = client.chat(**kwargs)
        return res.message.content[0].text

    else:
        raise ValueError(f"Provider {provider} not supported for eval execution")

# ---- Orchestrator ----

def run_eval(dataset_name: str,
             scorer: str,
             model: str = None,
             provider: str = None,
             run_name: str = None,
             rubric: str = None,
             baseline_run_id: str = None) -> dict:
    """
    Run an evaluation against a dataset.
    """
    dataset = get_dataset(dataset_name)
    dataset_id = dataset["dataset_id"]
    
    conn = get_connection()
    
    # Resolve provider/model defaults if not overridden
    if not provider or not model:
        for item in dataset["items"]:
            if item["trace_id"]:
                row = conn.execute("SELECT provider, model FROM traces WHERE id = ?", (item["trace_id"],)).fetchone()
                if row:
                    if not provider:
                        provider = row[0]
                    if not model:
                        model = row[1]
                    break
        if not provider:
            provider = "openai"
        if not model:
            model = "gpt-4o"

    eval_run_id = str(uuid.uuid4())
    started_at = utcnow_naive().isoformat()
    name = run_name or f"Eval - {dataset_name} ({started_at[:16]})"
    
    # Insert initial eval_run
    with conn:
        conn.execute(
            """
            INSERT INTO eval_runs (id, dataset_id, name, model, provider, status, started_at, total_items, baseline_run_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (eval_run_id, dataset_id, name, model, provider, "running", started_at, len(dataset["items"]), baseline_run_id)
        )
        
    passed_count = 0
    failed_count = 0
    error_count = 0
    first_error = None
    
    for item in dataset["items"]:
        call_ts = int(time.time())
        actual_output = None
        error_msg = None
        
        # 1. Make live LLM call
        try:
            actual_output = _make_llm_call(provider, model, item["input_json"])
        except Exception as e:
            error_msg = str(e)
            error_count += 1
            if first_error is None:
                first_error = error_msg
            
        # 2. Score actual output
        if error_msg:
            score_res = {"score": 0.0, "passed": False, "rationale": f"LLM call failed: {error_msg}"}
        else:
            if scorer == "exact_match":
                score_res = score_exact_match(actual_output, item["expected_output"])
            elif scorer == "contains":
                score_res = score_contains(actual_output, item["expected_output"])
            elif scorer == "regex":
                score_res = score_regex(actual_output, item["expected_output"])
            elif scorer == "llm_judge":
                score_res = score_llm_judge(actual_output, item["expected_output"], rubric)
            else:
                score_res = {"score": 0.0, "passed": False, "rationale": f"Unknown scorer type '{scorer}'"}
                
        # Wait for queue worker to record trace
        time.sleep(1.2)
        
        # 3. Retrieve new trace ID
        new_trace_row = conn.execute(
            "SELECT id FROM traces WHERE timestamp >= ? AND parent_trace_id IS NULL ORDER BY timestamp DESC LIMIT 1",
            (call_ts,)
        ).fetchone()
        new_trace_id = new_trace_row[0] if new_trace_row else None
        
        # 4. Record result
        if score_res["passed"]:
            passed_count += 1
        else:
            failed_count += 1
            
        with conn:
            conn.execute(
                """
                INSERT INTO eval_results (id, eval_run_id, item_id, trace_id, scorer_type, score, passed, rationale, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    eval_run_id,
                    item["item_id"],
                    new_trace_id,
                    scorer,
                    score_res["score"],
                    1 if score_res["passed"] else 0,
                    score_res["rationale"],
                    utcnow_naive().isoformat()
                )
            )
            
    # Complete eval run
    completed_at = utcnow_naive().isoformat()
    with conn:
        conn.execute(
            """
            UPDATE eval_runs
            SET status = 'complete', completed_at = ?, passed_items = ?, failed_items = ?
            WHERE id = ?
            """,
            (completed_at, passed_count, failed_count, eval_run_id)
        )
        
    total = len(dataset["items"])
    pass_rate = (passed_count / total) if total > 0 else 0.0
    
    return {
        "eval_run_id": eval_run_id,
        "dataset_name": dataset_name,
        "scorer": scorer,
        "total": total,
        "passed": passed_count,
        "failed": failed_count,
        "errors": error_count,
        "first_error": first_error,
        "pass_rate": pass_rate
    }


def compare_eval_runs(baseline_run_id: str, new_run_id: str) -> dict:
    """
    Compare two eval runs against the same dataset and produce a regression report.
    """
    conn = get_connection()
    
    # Fetch runs
    baseline_run = conn.execute(
        "SELECT dataset_id, total_items, passed_items, failed_items FROM eval_runs WHERE id = ?",
        (baseline_run_id,)
    ).fetchone()
    if not baseline_run:
        raise ValueError(f"Baseline run ID '{baseline_run_id}' not found.")
        
    new_run = conn.execute(
        "SELECT dataset_id, total_items, passed_items, failed_items FROM eval_runs WHERE id = ?",
        (new_run_id,)
    ).fetchone()
    if not new_run:
        raise ValueError(f"New run ID '{new_run_id}' not found.")
        
    # Check same dataset
    if baseline_run[0] != new_run[0]:
        raise ValueError("Cannot compare runs from different datasets.")
        
    dataset_row = conn.execute("SELECT name FROM datasets WHERE id = ?", (baseline_run[0],)).fetchone()
    dataset_name = dataset_row[0] if dataset_row else "unknown"
    
    # Fetch results
    baseline_results = conn.execute(
        "SELECT item_id, passed FROM eval_results WHERE eval_run_id = ?",
        (baseline_run_id,)
    ).fetchall()
    
    new_results = conn.execute(
        "SELECT item_id, passed FROM eval_results WHERE eval_run_id = ?",
        (new_run_id,)
    ).fetchall()
    
    base_map = {r[0]: bool(r[1]) for r in baseline_results}
    new_map = {r[0]: bool(r[1]) for r in new_results}
    
    items_report = []
    all_item_ids = set(base_map.keys()).union(new_map.keys())
    
    for item_id in all_item_ids:
        base_pass = base_map.get(item_id, False)
        new_pass = new_map.get(item_id, False)
        
        if base_pass and new_pass:
            status = "same_pass"
        elif not base_pass and not new_pass:
            status = "same_fail"
        elif base_pass and not new_pass:
            status = "regression"
        else:
            status = "improvement"
            
        items_report.append({
            "item_id": item_id,
            "baseline_passed": base_pass,
            "new_passed": new_pass,
            "status": status
        })
        
    items_report.sort(key=lambda x: x["item_id"])
    
    base_total = baseline_run[1]
    base_passed = baseline_run[2]
    base_rate = (base_passed / base_total) if base_total > 0 else 0.0
    
    new_total = new_run[1]
    new_passed = new_run[2]
    new_rate = (new_passed / new_total) if new_total > 0 else 0.0
    
    delta = round(new_rate - base_rate, 4)
    regressed = new_rate < base_rate
    
    return {
        "baseline_run_id": baseline_run_id,
        "new_run_id": new_run_id,
        "dataset_name": dataset_name,
        "baseline_pass_rate": base_rate,
        "new_pass_rate": new_rate,
        "delta": delta,
        "regressed": regressed,
        "items": items_report
    }


def run_regression(dataset_name: str,
                   baseline_run_id: str,
                   scorer: str,
                   model: str = None,
                   provider: str = None,
                   run_name: str = None,
                   rubric: str = None) -> dict:
    """
    Run a new eval run against the dataset with baseline_run_id set, then return comparison report.
    """
    new_summary = run_eval(
        dataset_name=dataset_name,
        scorer=scorer,
        model=model,
        provider=provider,
        run_name=run_name,
        rubric=rubric,
        baseline_run_id=baseline_run_id
    )
    new_run_id = new_summary["eval_run_id"]
    return compare_eval_runs(baseline_run_id, new_run_id)

