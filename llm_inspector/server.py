"""
server.py — FastAPI dashboard backend for llm_inspector.

Endpoints
---------
  GET /                          → serves index.html
  GET /api/traces                → trace list (summary fields only)
  GET /api/traces/{trace_id}     → single trace with parsed JSON blobs

Reads traces.db via get_connection() from storage.py — no schema or
connection logic is duplicated here.
"""

import datetime
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import llm_inspector
from llm_inspector.storage import get_connection
from llm_inspector.pricing import PRICING

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

# Patch SDKs and start queue worker so replay calls are captured automatically
llm_inspector.auto()

app = FastAPI(
    title="llm_inspector",
    description="Local observability dashboard for LLM traces.",
    version="0.3.0",
    docs_url="/api/docs",
    redoc_url=None,
)

_STATIC_DIR = Path(__file__).parent / "static"

# Mount static assets at /static (CSS, JS, etc.)
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_conn():
    """
    Wraps storage.get_connection(), adding row_factory so rows can be
    accessed by column name (row["id"] instead of row[0]).
    """
    import sqlite3 as _sqlite3
    conn = get_connection()
    conn.row_factory = _sqlite3.Row
    return conn


def _ts_to_iso(unix_ts) -> str | None:
    """Convert a unix integer timestamp to an ISO-8601 UTC string."""
    if unix_ts is None:
        return None
    return datetime.datetime.fromtimestamp(
        unix_ts, tz=datetime.timezone.utc
    ).isoformat()


def _safe_parse_json(raw: str | None):
    """
    Parse a JSON string into a Python object.
    Returns the raw string on failure (never raises).
    Returns None if raw is None.
    """
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw

def _classify_failure(error_msg: str | None) -> str | None:
    if not error_msg:
        return None
    msg = error_msg.lower()
    if "rate limit" in msg or "429" in msg: return "rate_limit"
    if "timeout" in msg or "timed out" in msg: return "timeout"
    if "authentication" in msg or "401" in msg or "invalid api key" in msg: return "auth_error"
    if "invalid_request" in msg or "400" in msg: return "invalid_request"
    return "unknown_error"

def _compute_cost(model: str, p_tok: int | None, c_tok: int | None, pricing_map: dict) -> float | None:
    if model not in pricing_map or p_tok is None or c_tok is None:
        return None
    rates = pricing_map[model]
    return (p_tok / 1000.0 * rates["prompt"]) + (c_tok / 1000.0 * rates["completion"])

# Helper to load pricing map from DB
def _get_pricing_map(conn) -> dict:
    rows = conn.execute("SELECT model, prompt_price_per_1k, completion_price_per_1k FROM model_pricing").fetchall()
    return {
        row["model"]: {
            "prompt": row["prompt_price_per_1k"],
            "completion": row["completion_price_per_1k"]
        }
        for row in rows
    }

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/api/providers/available")
def get_available_providers():
    from llm_inspector.config import get_provider_credentials

    bedrock_available = False
    try:
        import os
        if os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"):
            bedrock_available = True
        else:
            import boto3
            session = boto3.Session()
            credentials = session.get_credentials()
            if credentials is not None:
                bedrock_available = True
    except Exception:
        pass

    return [
        {"provider": "openai", "available": bool(get_provider_credentials("openai")["api_key"])},
        {"provider": "anthropic", "available": bool(get_provider_credentials("anthropic")["api_key"])},
        {"provider": "deepseek", "available": bool(get_provider_credentials("deepseek")["api_key"])},
        {"provider": "gemini", "available": bool(get_provider_credentials("gemini")["api_key"])},
        {"provider": "groq", "available": bool(get_provider_credentials("groq")["api_key"])},
        {"provider": "mistral", "available": bool(get_provider_credentials("mistral")["api_key"])},
        {"provider": "perplexity", "available": bool(get_provider_credentials("perplexity")["api_key"])},
        {"provider": "together", "available": bool(get_provider_credentials("together")["api_key"])},
        {"provider": "openrouter", "available": bool(get_provider_credentials("openrouter")["api_key"])},
        {"provider": "fireworks", "available": bool(get_provider_credentials("fireworks")["api_key"])},
        {"provider": "azure_openai", "available": bool(get_provider_credentials("azure_openai")["api_key"])},
        {"provider": "cohere", "available": bool(get_provider_credentials("cohere")["api_key"])},
        {"provider": "bedrock", "available": bedrock_available},
        {"provider": "ollama", "available": bool(get_provider_credentials("ollama")["api_key"])}
    ]

class PromptCreateRequest(BaseModel):
    name: str
    text: str

@app.get("/api/prompts")
def api_list_prompts():
    from llm_inspector.prompts import list_prompts
    return list_prompts()

@app.get("/api/prompts/{name}/versions")
def api_get_prompt_versions(name: str):
    from llm_inspector.prompts import get_prompt_versions
    try:
        return get_prompt_versions(name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.post("/api/prompts")
def api_register_prompt(req: PromptCreateRequest):
    from llm_inspector.prompts import register_prompt
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="Prompt name cannot be empty")
    return register_prompt(req.name, req.text)

@app.get("/api/prompts/{name}")
def api_get_prompt(name: str):
    from llm_inspector.prompts import get_prompt
    try:
        return get_prompt(name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

class DatasetCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None

class DatasetAddItemsRequest(BaseModel):
    trace_ids: List[str]

class DatasetSetExpectedRequest(BaseModel):
    expected_output: str

@app.get("/api/datasets")
def api_list_datasets():
    from llm_inspector.datasets import list_datasets
    return list_datasets()

@app.post("/api/datasets")
def api_create_dataset(req: DatasetCreateRequest):
    from llm_inspector.datasets import create_dataset
    try:
        return create_dataset(req.name, req.description)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))

@app.get("/api/datasets/{name}")
def api_get_dataset(name: str):
    from llm_inspector.datasets import get_dataset
    try:
        return get_dataset(name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.post("/api/datasets/{name}/items")
def api_add_to_dataset(name: str, req: DatasetAddItemsRequest):
    from llm_inspector.datasets import add_to_dataset
    try:
        return add_to_dataset(name, req.trace_ids)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.put("/api/datasets/{name}/items/{item_id}/expected")
def api_set_expected_output(name: str, item_id: str, req: DatasetSetExpectedRequest):
    from llm_inspector.datasets import set_expected_output
    try:
        set_expected_output(name, item_id, req.expected_output)
        return {"status": "ok"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.delete("/api/datasets/{name}")
def api_delete_dataset(name: str):
    from llm_inspector.datasets import delete_dataset
    try:
        delete_dataset(name)
        return {"status": "ok"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

class EvalRunRequest(BaseModel):
    dataset_name: str
    scorer: str
    model: Optional[str] = None
    provider: Optional[str] = None
    run_name: Optional[str] = None
    rubric: Optional[str] = None

@app.post("/api/evals/run")
def api_run_eval(req: EvalRunRequest):
    from llm_inspector.evals import run_eval
    try:
        return run_eval(
            dataset_name=req.dataset_name,
            scorer=req.scorer,
            model=req.model,
            provider=req.provider,
            run_name=req.run_name,
            rubric=req.rubric
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

@app.get("/api/evals")
def api_list_eval_runs():
    conn = _get_conn()
    try:
        rows = conn.execute(
            """
            SELECT r.id, r.dataset_id, r.name, r.model, r.provider, r.prompt_id, r.prompt_version,
                   r.status, r.started_at, r.completed_at, r.total_items, r.passed_items, r.failed_items,
                   d.name as dataset_name
            FROM eval_runs r
            JOIN datasets d ON r.dataset_id = d.id
            ORDER BY r.started_at DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

@app.get("/api/evals/{eval_run_id}")
def api_get_eval_run(eval_run_id: str):
    conn = _get_conn()
    try:
        run_row = conn.execute(
            """
            SELECT r.id, r.dataset_id, r.name, r.model, r.provider, r.prompt_id, r.prompt_version,
                   r.status, r.started_at, r.completed_at, r.total_items, r.passed_items, r.failed_items,
                   d.name as dataset_name
            FROM eval_runs r
            JOIN datasets d ON r.dataset_id = d.id
            WHERE r.id = ?
            """,
            (eval_run_id,)
        ).fetchone()
        if not run_row:
            raise HTTPException(status_code=404, detail="Eval run not found")
            
        results_rows = conn.execute(
            """
            SELECT res.id, res.eval_run_id, res.item_id, res.trace_id, res.scorer_type,
                   res.score, res.passed, res.rationale, res.created_at,
                   item.input_json, item.expected_output,
                   t.response_json
            FROM eval_results res
            JOIN dataset_items item ON res.item_id = item.id
            LEFT JOIN traces t ON res.trace_id = t.id
            WHERE res.eval_run_id = ?
            ORDER BY res.created_at ASC
            """,
            (eval_run_id,)
        ).fetchall()
        
        results = []
        for r in results_rows:
            try:
                parsed_input = json.loads(r["input_json"])
            except Exception:
                parsed_input = r["input_json"]
            
            parsed_response = None
            if r["response_json"]:
                try:
                    parsed_response = json.loads(r["response_json"])
                except Exception:
                    parsed_response = r["response_json"]
                    
            results.append({
                "id": r["id"],
                "eval_run_id": r["eval_run_id"],
                "item_id": r["item_id"],
                "trace_id": r["trace_id"],
                "scorer_type": r["scorer_type"],
                "score": r["score"],
                "passed": bool(r["passed"]),
                "rationale": r["rationale"],
                "created_at": r["created_at"],
                "input_json": parsed_input,
                "expected_output": r["expected_output"],
                "response_json": parsed_response
            })
            
        run_data = dict(run_row)
        run_data["results"] = results
        return run_data
    finally:
        conn.close()

class EvalRegressionRequest(BaseModel):
    dataset_name: str
    baseline_run_id: str
    scorer: str
    model: Optional[str] = None
    provider: Optional[str] = None
    run_name: Optional[str] = None
    rubric: Optional[str] = None

@app.post("/api/evals/regression")
def api_run_regression(req: EvalRegressionRequest):
    from llm_inspector.evals import run_regression
    try:
        return run_regression(
            dataset_name=req.dataset_name,
            baseline_run_id=req.baseline_run_id,
            scorer=req.scorer,
            model=req.model,
            provider=req.provider,
            run_name=req.run_name,
            rubric=req.rubric
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/evals/{eval_run_id}/compare/{baseline_run_id}")
def api_compare_eval_runs(eval_run_id: str, baseline_run_id: str):
    from llm_inspector.evals import compare_eval_runs
    try:
        return compare_eval_runs(baseline_run_id=baseline_run_id, new_run_id=eval_run_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

class AnnotateRequest(BaseModel):
    rating: int
    note: Optional[str] = None

@app.post("/api/traces/{trace_id}/annotate")
def api_annotate(trace_id: str, req: AnnotateRequest):
    from llm_inspector.annotations import annotate
    if req.rating not in (1, -1):
        raise HTTPException(status_code=400, detail="Rating must be either 1 or -1")
    try:
        return annotate(trace_id, req.rating, req.note)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/traces/{trace_id}/annotation")
def api_get_annotation(trace_id: str):
    from llm_inspector.annotations import get_annotation
    anno = get_annotation(trace_id)
    if anno is None:
        raise HTTPException(status_code=404, detail="No annotation found for this trace")
    return anno

@app.delete("/api/traces/{trace_id}/annotation")
def api_delete_annotation(trace_id: str):
    from llm_inspector.annotations import delete_annotation
    delete_annotation(trace_id)
    return {"deleted": True}

@app.get("/api/annotations")
def api_list_annotations(rating: Optional[int] = Query(default=None)):
    from llm_inspector.annotations import list_annotations
    try:
        return list_annotations(rating)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

class RetentionDaysRequest(BaseModel):
    retention_days: int

class PurgeRequest(BaseModel):
    dry_run: Optional[bool] = True

class BudgetRequest(BaseModel):
    scope_type: str
    threshold: float
    period: str
    scope_value: Optional[str] = None
    notify_webhook: Optional[str] = None
    notify_slack: Optional[str] = None

@app.get("/api/budgets")
def api_get_budgets():
    from llm_inspector.budgets import get_budgets
    return get_budgets()

@app.post("/api/budgets")
def api_post_budget(req: BudgetRequest):
    from llm_inspector.budgets import set_budget
    try:
        return set_budget(
            scope_type=req.scope_type,
            threshold=req.threshold,
            period=req.period,
            scope_value=req.scope_value,
            notify_webhook=req.notify_webhook,
            notify_slack=req.notify_slack
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/budgets/{budget_id}")
def api_delete_budget(budget_id: str):
    from llm_inspector.budgets import delete_budget
    delete_budget(budget_id)
    return {"deleted": True}

@app.get("/api/budgets/alerts")
def api_get_alerts(acknowledged: Optional[int] = Query(default=None)):
    from llm_inspector.budgets import get_alert_log
    logs = get_alert_log()
    if acknowledged is not None:
        logs = [log for log in logs if int(log["acknowledged"]) == acknowledged]
    return logs

@app.post("/api/budgets/alerts/{alert_id}/acknowledge")
def api_acknowledge_alert(alert_id: str):
    from llm_inspector.budgets import acknowledge_alert
    acknowledge_alert(alert_id)
    return {"acknowledged": True}

@app.get("/api/anomalies/check")
def api_check_anomalies():
    from llm_inspector.anomalies import run_anomaly_checks
    return run_anomaly_checks()

@app.get("/api/alerts")
def api_get_combined_alerts(acknowledged: Optional[int] = Query(default=None),
                            alert_type: Optional[str] = Query(default=None)):
    from llm_inspector.budgets import get_alert_log
    logs = get_alert_log()
    if acknowledged is not None:
        logs = [log for log in logs if int(log["acknowledged"]) == acknowledged]
    if alert_type is not None:
        logs = [log for log in logs if log["alert_type"] == alert_type]
    return logs

@app.get("/api/settings/retention")
def api_get_retention():
    from llm_inspector.retention import get_retention_days
    days = get_retention_days()
    return {
        "retention_days": days,
        "message": "Keep forever" if days == 0 else f"{days} days"
    }

@app.post("/api/settings/retention")
def api_post_retention(req: RetentionDaysRequest):
    from llm_inspector.retention import set_retention_days
    try:
        set_retention_days(req.retention_days)
        return {"success": True}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/retention/purge")
def api_post_purge(req: PurgeRequest):
    from llm_inspector.retention import purge_old_traces
    dry = req.dry_run if req.dry_run is not None else True
    return purge_old_traces(dry_run=dry)

@app.get("/api/attribution/users")
def api_get_attribution_users(period: str = Query(default="all_time"), limit: int = Query(default=20)):
    from llm_inspector.attribution import get_cost_by_user
    return get_cost_by_user(period=period, limit=limit)

@app.get("/api/attribution/tags")
def api_get_attribution_tags(period: str = Query(default="all_time"), limit: int = Query(default=20)):
    from llm_inspector.attribution import get_cost_by_tag
    return get_cost_by_tag(period=period, limit=limit)

@app.get("/api/attribution/providers")
def api_get_attribution_providers(period: str = Query(default="all_time")):
    from llm_inspector.attribution import get_cost_by_provider
    return get_cost_by_provider(period=period)

@app.get("/api/attribution/timeline")
def api_get_attribution_timeline(period: str = Query(default="week"), granularity: str = Query(default="day")):
    from llm_inspector.attribution import get_cost_timeline
    return get_cost_timeline(period=period, granularity=granularity)

@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    """Serve the dashboard SPA."""
    return FileResponse(str(_STATIC_DIR / "index.html"))


@app.get("/api/traces")
def list_traces(
    limit: int = Query(default=50, ge=1, le=1000, description="Max rows to return"),
    provider: Optional[str] = Query(default=None, description="Filter by provider"),
    status: Optional[str] = Query(default=None, description="Filter by status (ok|error)"),
    search: Optional[str] = Query(default=None, description="Search request/response JSON text"),
    include_demo: bool = Query(default=False, description="Include demo traces"),
    root_trace_id: Optional[str] = Query(default=None, description="Filter by root_trace_id"),
    rating: Optional[int] = Query(default=None, description="Filter by annotation rating (1 or -1)"),
):
    """
    Return a JSON array of trace summaries, newest first.

    Deliberately excludes request_json / response_json blobs to keep
    the list payload small — use GET /api/traces/{id} for full detail.
    """
    conn = _get_conn()
    try:
        where_clauses, params = [], []
        if provider:
            where_clauses.append("provider = ?")
            params.append(provider)
        if status:
            where_clauses.append("status = ?")
            params.append(status)
        if search:
            where_clauses.append("(request_json LIKE ? OR response_json LIKE ?)")
            params.extend([f"%{search}%", f"%{search}%"])
        if root_trace_id:
            where_clauses.append("root_trace_id = ?")
            params.append(root_trace_id)

        if not include_demo:
            where_clauses.append("(tags IS NULL OR tags NOT LIKE '%demo%')")

        from_sql = "traces"
        if rating is not None:
            from_sql = "traces JOIN annotations ON traces.id = annotations.trace_id"
            where_clauses.append("annotations.rating = ?")
            params.append(rating)

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        params.append(limit)

        rows = conn.execute(
            f"""
            SELECT traces.id, provider, model, status, latency_ms,
                   timestamp, prompt_tokens, completion_tokens, error_message, pinned, tags,
                   parent_trace_id, root_trace_id, span_type
            FROM {from_sql}
            {where_sql}
            ORDER BY timestamp DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        
        pricing_map = _get_pricing_map(conn)
        
        results = []
        for row in rows:
            results.append({
                "id":                row["id"],
                "provider":          row["provider"],
                "model":             row["model"],
                "status":            row["status"],
                "failure_type":      _classify_failure(row["error_message"]) if row["status"] == "error" else None,
                "latency_ms":        row["latency_ms"],
                "timestamp":         _ts_to_iso(row["timestamp"]),
                "prompt_tokens":     row["prompt_tokens"],
                "completion_tokens": row["completion_tokens"],
                "cost":              _compute_cost(row["model"], row["prompt_tokens"], row["completion_tokens"], pricing_map),
                "pinned":            row["pinned"],
                "tags":              row["tags"],
                "parent_trace_id":   row["parent_trace_id"],
                "root_trace_id":     row["root_trace_id"],
                "span_type":         row["span_type"]
            })
        return results

    finally:
        conn.close()


@app.get("/api/traces/{trace_id}")
def get_trace(trace_id: str):
    """
    Return the full row for a single trace, with request_json and
    response_json parsed into real nested JSON objects (not escaped strings).
    """
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM traces WHERE id = ?", (trace_id,)
        ).fetchone()
        
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"No trace found with id {trace_id!r}",
            )

        d = dict(row)
        pricing_map = _get_pricing_map(conn)
        res_dict = {
            "id":                d["id"],
            "timestamp":         _ts_to_iso(d["timestamp"]),
            "provider":          d["provider"],
            "model":             d["model"],
            "status":            d["status"],
            "failure_type":      _classify_failure(d["error_message"]) if d["status"] == "error" else None,
            "latency_ms":        d["latency_ms"],
            "prompt_tokens":     d["prompt_tokens"],
            "completion_tokens": d["completion_tokens"],
            "cost":              _compute_cost(d["model"], d["prompt_tokens"], d["completion_tokens"], pricing_map),
            "error_message":     d["error_message"],
            "user_id":           d["user_id"],
            "parent_trace_id":   d["parent_trace_id"],
            "pinned":            d["pinned"],
            "tags":              d["tags"],
            "request_json":      _safe_parse_json(d["request_json"]),
            "response_json":     _safe_parse_json(d["response_json"]),
            "root_trace_id":     d["root_trace_id"],
            "span_type":         d["span_type"],
            "ttft_ms":           d["ttft_ms"],
            "tool_calls":        _safe_parse_json(d["tool_calls"]) if d["tool_calls"] else None,
            "redacted":          d["redacted"] if "redacted" in d else 0,
            "annotation":        None
        }
        from llm_inspector.annotations import get_annotation
        anno = get_annotation(trace_id)
        if anno:
            res_dict["annotation"] = {
                "rating": anno["rating"],
                "note": anno["note"]
            }
        return res_dict
    finally:
        conn.close()


class ReplayRequest(BaseModel):
    model: Optional[str] = None
    provider: Optional[str] = None
    base_url: Optional[str] = None
    messages: Optional[List[Dict[str, Any]]] = None
    contents: Optional[Any] = None  # for Gemini


@app.post("/api/traces/{trace_id}/replay")
def replay_trace(trace_id: str, req: ReplayRequest):
    conn = _get_conn()
    try:
        row = conn.execute("SELECT * FROM traces WHERE id = ?", (trace_id,)).fetchone()
    finally:
        conn.close()

    if row is None:
        raise HTTPException(status_code=404, detail=f"No trace found with id {trace_id!r}")

    d = dict(row)
    provider = req.provider or d["provider"]
    request_json_str = d["request_json"] or "{}"
    kwargs = _safe_parse_json(request_json_str) or {}
    
    # Force synchronous execution for replays. If we pass stream=True, the SDK returns a 
    # generator which we never consume, so the trace is never generated and the call hangs/drops.
    kwargs.pop("stream", None)
    kwargs.pop("stream_options", None)

    # Override model if provided
    if req.model:
        kwargs["model"] = req.model

    # Clean up kwargs if switching providers (e.g. anthropic max_tokens to openai max_completion_tokens)
    if req.provider and req.provider != d["provider"]:
        # Basic cleanup - advanced mapping could go here
        if req.provider == 'openai' and 'max_tokens' in kwargs:
             kwargs['max_completion_tokens'] = kwargs.pop('max_tokens')
        elif req.provider == 'anthropic' and 'max_completion_tokens' in kwargs:
             kwargs['max_tokens'] = kwargs.pop('max_completion_tokens')

    # Override messages/contents if provided
    if req.messages is not None:
        if provider == "openai" or provider == "anthropic" or provider == "deepseek":
            kwargs["messages"] = req.messages
            kwargs.pop("contents", None)
        elif provider == "gemini":
            kwargs["contents"] = req.messages  # Map frontend messages array back to contents
            kwargs.pop("messages", None)
            
    if req.contents is not None and provider == "gemini":
        kwargs["contents"] = req.contents
        kwargs.pop("messages", None)

    # Execute SDK call
    # Capture time BEFORE the call so we can identify the newly-created trace
    # regardless of which provider SDK actually records it under.
    call_ts = int(time.time())
    
    try:
        from llm_inspector.config import get_provider_credentials
        creds = get_provider_credentials(provider)

        if provider == "openai" or req.base_url:
            if req.base_url:
                compat_creds = get_provider_credentials("openai-compatible")
                api_key = compat_creds["api_key"]
                base_url = req.base_url
            else:
                api_key = creds["api_key"]
                base_url = None

            if not api_key and not req.base_url:
                raise HTTPException(status_code=400, detail="No OPENAI_API_KEY configured for openai — add it to .env or call configure() and restart the server.")

            import openai
            client_kwargs = {}
            client_kwargs["api_key"] = api_key or "custom"
            if base_url:
                client_kwargs["base_url"] = base_url

            client = openai.OpenAI(**client_kwargs)
            client.chat.completions.create(**kwargs)

        elif provider == "deepseek":
            deepseek_key = creds["api_key"]
            base_url = creds["base_url"] or "https://api.deepseek.com"
            if not deepseek_key:
                raise HTTPException(status_code=400, detail="No DEEPSEEK_API_KEY configured for deepseek — add it to .env or call configure() and restart the server.")
            import openai
            client = openai.OpenAI(api_key=deepseek_key, base_url=base_url)
            client.chat.completions.create(**kwargs)

        elif provider == "anthropic":
            api_key = creds["api_key"]
            if not api_key:
                raise HTTPException(status_code=400, detail="No ANTHROPIC_API_KEY configured for anthropic — add it to .env or call configure() and restart the server.")

            import anthropic
            client = anthropic.Anthropic(api_key=api_key)
            client.messages.create(**kwargs)

        elif provider == "gemini":
            api_key = creds["api_key"]
            if not api_key:
                raise HTTPException(status_code=400, detail="No GEMINI_API_KEY configured for gemini — add it to .env or call configure() and restart the server.")

            import google.genai
            client = google.genai.Client(api_key=api_key)
            client.models.generate_content(**kwargs)

        elif provider == "azure_openai":
            api_key = creds["api_key"]
            endpoint = creds["base_url"]
            if not endpoint:
                raise HTTPException(status_code=400, detail="No AZURE_OPENAI_ENDPOINT configured for azure_openai — add it to .env or call configure() and restart the server.")
            if not api_key:
                raise HTTPException(status_code=400, detail="No AZURE_OPENAI_API_KEY configured for azure_openai — add it to .env or call configure() and restart the server.")

            from openai import AzureOpenAI
            client = AzureOpenAI(
                api_key=api_key,
                azure_endpoint=endpoint,
                api_version=creds.get("api_version", "2024-02-01")
            )
            client.chat.completions.create(**kwargs)

        elif provider == "cohere":
            api_key = creds["api_key"]
            if not api_key:
                raise HTTPException(status_code=400, detail="No COHERE_API_KEY configured for cohere — add it to .env or call configure() and restart the server.")
            import cohere as cohere_sdk
            client = cohere_sdk.ClientV2(api_key=api_key)
            client.chat(**kwargs)

        elif provider == "bedrock":
            raise HTTPException(status_code=501, detail="Bedrock replay requires a configured boto3 client — use wrap_bedrock() in your application code")

        else:
            raise HTTPException(status_code=400, detail=f"Replay not supported for provider {provider}")

    except HTTPException:
        raise
    except Exception as e:
        return JSONResponse(status_code=502, content={"detail": f"Provider API Error: {str(e)}"})

    # Wait for queue worker to flush (batch flush is 1s, sleep 1.5s to be safe)
    time.sleep(1.5)

    conn = _get_conn()
    try:
        # Find the most recent trace written AFTER our call started that has no parent set yet.
        # We intentionally do NOT filter by provider here — deepseek replays go through the
        # openai SDK so they land as provider="openai" in the DB, not "deepseek".
        new_row = conn.execute(
            """SELECT id FROM traces
               WHERE timestamp >= ? AND parent_trace_id IS NULL
               ORDER BY timestamp DESC LIMIT 1""",
            (call_ts,)
        ).fetchone()
        if new_row:
            conn.execute("UPDATE traces SET parent_trace_id = ? WHERE id = ?", (trace_id, new_row["id"]))
            conn.commit()
    finally:
        conn.close()

    new_trace_id = new_row["id"] if new_row else None
    return {"success": True, "new_trace_id": new_trace_id}

@app.get("/api/traces/{trace_id}/history")
def get_trace_history(trace_id: str):
    conn = _get_conn()
    try:
        rows = conn.execute(
            """
            WITH RECURSIVE
            lineage AS (
                -- Base case: find the root by traversing UP
                SELECT * FROM traces WHERE id = ?
                UNION
                SELECT t.* FROM traces t
                JOIN lineage l ON l.parent_trace_id = t.id
            ),
            root AS (
                SELECT id FROM lineage WHERE parent_trace_id IS NULL LIMIT 1
            ),
            family AS (
                -- Now traverse DOWN from the root
                SELECT * FROM traces WHERE id = (SELECT id FROM root)
                UNION
                SELECT t.* FROM traces t
                JOIN family f ON t.parent_trace_id = f.id
            )
            SELECT id, timestamp, provider, model, status, latency_ms,
                   prompt_tokens, completion_tokens, error_message, parent_trace_id, response_json
            FROM family
            ORDER BY timestamp ASC
            """, (trace_id,)
        ).fetchall()
        
        # If the trace wasn't found at all, return 404
        if not rows and not conn.execute("SELECT 1 FROM traces WHERE id = ?", (trace_id,)).fetchone():
             raise HTTPException(status_code=404, detail="Trace not found")
             
    finally:
        conn.close()

    return [
        {
            "id": row["id"],
            "timestamp": _ts_to_iso(row["timestamp"]),
            "provider": row["provider"],
            "model": row["model"],
            "status": row["status"],
            "latency_ms": row["latency_ms"],
            "parent_trace_id": row["parent_trace_id"],
            "response_json": _safe_parse_json(row["response_json"]),
            "error_message": row["error_message"]
        } for row in rows
    ]

@app.post("/api/traces/{trace_id}/pin")
def toggle_pin(trace_id: str):
    conn = _get_conn()
    try:
        row = conn.execute("SELECT pinned FROM traces WHERE id = ?", (trace_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Trace not found")
        
        new_pinned = 0 if row["pinned"] == 1 else 1
        conn.execute("UPDATE traces SET pinned = ? WHERE id = ?", (new_pinned, trace_id))
        conn.commit()
        return {"id": trace_id, "pinned": new_pinned}
    finally:
        conn.close()

class TagsRequest(BaseModel):
    tags: str

@app.post("/api/traces/{trace_id}/tags")
def set_tags(trace_id: str, req: TagsRequest):
    conn = _get_conn()
    try:
        if not conn.execute("SELECT 1 FROM traces WHERE id = ?", (trace_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Trace not found")
            
        conn.execute("UPDATE traces SET tags = ? WHERE id = ?", (req.tags, trace_id))
        conn.commit()
        return {"id": trace_id, "tags": req.tags}
    finally:
        conn.close()

class CompareRequestModel(BaseModel):
    provider: str
    model: str
    
class CompareRequest(BaseModel):
    models: List[CompareRequestModel]
    messages: Optional[List[Dict[str, Any]]] = None
    base_url: Optional[str] = None

@app.post("/api/traces/{trace_id}/compare")
def compare_models(trace_id: str, req: CompareRequest):
    results = []
    for item in req.models:
        try:
            res = replay_trace(trace_id, ReplayRequest(model=item.model, provider=item.provider, base_url=req.base_url, messages=req.messages))
            results.append({
                "provider": item.provider,
                "model": item.model,
                "new_trace_id": res["new_trace_id"],
                "success": True,
                "error_message": None
            })
        except HTTPException as e:
            results.append({
                "provider": item.provider,
                "model": item.model,
                "new_trace_id": None,
                "success": False,
                "error_message": str(e.detail)
            })
        except Exception as e:
            results.append({
                "provider": item.provider,
                "model": item.model,
                "new_trace_id": None,
                "success": False,
                "error_message": str(e)
            })
    return results

@app.get("/api/stats/cost")
def get_cost_stats():
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT model, prompt_tokens, completion_tokens, timestamp FROM traces").fetchall()
        pricing_map = _get_pricing_map(conn)
    finally:
        conn.close()
        
    now = time.time()
    day_sec = 24 * 3600
    week_sec = 7 * day_sec
    
    cost_today = 0.0
    cost_week = 0.0
    cost_all = 0.0
    
    for row in rows:
        c = _compute_cost(row["model"], row["prompt_tokens"], row["completion_tokens"], pricing_map)
        if c is not None:
            cost_all += c
            if now - row["timestamp"] <= week_sec:
                cost_week += c
            if now - row["timestamp"] <= day_sec:
                cost_today += c
                
    return {
        "today": round(cost_today, 6),
        "week":  round(cost_week,  6),
        "all":   round(cost_all,   6),
    }

class PricingUpdate(BaseModel):
    prompt_price_per_1k: float
    completion_price_per_1k: float

@app.get("/api/pricing")
def get_pricing():
    conn = _get_conn()
    try:
        rows = conn.execute("SELECT * FROM model_pricing ORDER BY provider, model").fetchall()
        import datetime
        now = datetime.datetime.utcnow()
        results = []
        for r in rows:
            lv = r["last_verified"]
            days = 0
            if lv:
                try:
                    dt = datetime.datetime.fromisoformat(lv)
                    days = (now - dt).days
                except Exception:
                    pass
            results.append({
                "model": r["model"],
                "provider": r["provider"],
                "prompt_price_per_1k": r["prompt_price_per_1k"],
                "completion_price_per_1k": r["completion_price_per_1k"],
                "last_verified": lv,
                "days_since_verified": days
            })
        return results
    finally:
        conn.close()

@app.post("/api/pricing/{model}")
def update_pricing(model: str, req: PricingUpdate):
    conn = _get_conn()
    try:
        import datetime
        now_iso = datetime.datetime.utcnow().isoformat()
        res = conn.execute(
            "UPDATE model_pricing SET prompt_price_per_1k=?, completion_price_per_1k=?, last_verified=? WHERE model=?",
            (req.prompt_price_per_1k, req.completion_price_per_1k, now_iso, model)
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="Model not found")
        conn.commit()
        return {"success": True, "last_verified": now_iso}
    finally:
        conn.close()

@app.get("/api/pricing/stale")
def get_stale_pricing():
    conn = _get_conn()
    try:
        # Get unique models used in traces
        used_models = {r["model"] for r in conn.execute("SELECT DISTINCT model FROM traces").fetchall()}
        
        # Get all pricing info
        rows = conn.execute("SELECT model, last_verified FROM model_pricing").fetchall()
        import datetime
        now = datetime.datetime.utcnow()
        stale_models = []
        
        for r in rows:
            model = r["model"]
            if model not in used_models:
                continue
            
            lv = r["last_verified"]
            if lv:
                try:
                    dt = datetime.datetime.fromisoformat(lv)
                    if (now - dt).days > 7:
                        stale_models.append(model)
                except Exception:
                    stale_models.append(model)
            else:
                stale_models.append(model)
                
        return stale_models
    finally:
        conn.close()
