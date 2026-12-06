"""
seed_demo.py — Seeds rich, realistic demonstration data into traces.db
so the llm_inspector dashboard can be fully explored immediately.
"""

import datetime
import json
import random
import sqlite3
import time
import uuid
from llm_inspector import db_path, storage

def seed():
    conn = storage.get_connection()
    now = int(time.time())
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    print(f"Seeding demo data into {db_path()} ...")

    # 1. Seed Prompts
    prompt_id_1 = str(uuid.uuid4())
    conn.execute(
        "INSERT OR IGNORE INTO prompts (id, name, created_at) VALUES (?, ?, ?)",
        (prompt_id_1, "support-summarizer", now_iso)
    )
    conn.execute(
        "INSERT OR IGNORE INTO prompt_versions (id, prompt_id, version, text, created_at) VALUES (?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), prompt_id_1, 1, "Summarize this customer ticket concisely in 2 sentences:\n{ticket}", now_iso)
    )
    conn.execute(
        "INSERT OR IGNORE INTO prompt_versions (id, prompt_id, version, text, created_at) VALUES (?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), prompt_id_1, 2, "You are a professional customer support analyst. Summarize this customer ticket with key bullet points, root cause, and urgency (Low/Medium/High):\n{ticket}", now_iso)
    )

    prompt_id_2 = str(uuid.uuid4())
    conn.execute(
        "INSERT OR IGNORE INTO prompts (id, name, created_at) VALUES (?, ?, ?)",
        (prompt_id_2, "code-reviewer-prompt", now_iso)
    )
    conn.execute(
        "INSERT OR IGNORE INTO prompt_versions (id, prompt_id, version, text, created_at) VALUES (?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), prompt_id_2, 1, "Review this git diff for security vulnerabilities, concurrency bugs, and edge cases:\n{diff}", now_iso)
    )

    # 2. Seed Golden Datasets
    dataset_id = str(uuid.uuid4())
    conn.execute(
        "INSERT OR IGNORE INTO datasets (id, name, description, created_at) VALUES (?, ?, ?, ?)",
        (dataset_id, "customer-inquiry-evals", "Golden test cases for customer support categorization and sentiment analysis.", now_iso)
    )
    for i, (query, expected) in enumerate([
        ("Where is my order #12345? It was supposed to arrive yesterday.", "Shipping / Delayed Order inquiry"),
        ("I'd like to refund my subscription, charged twice on Nov 20.", "Billing / Duplicate charge refund request"),
        ("How do I invite team members to our workspace via API?", "Technical Support / Workspace invite API"),
    ]):
        conn.execute(
            "INSERT OR IGNORE INTO dataset_items (id, dataset_id, input_json, expected_output, created_at) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), dataset_id, json.dumps({"messages": [{"role": "user", "content": query}]}), expected, now_iso)
        )

    # 3. Seed Budgets
    budget_id = str(uuid.uuid4())
    conn.execute(
        "INSERT OR IGNORE INTO budgets (id, scope_type, scope_value, threshold, period, notify_webhook, notify_slack, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (budget_id, "global", None, 50.00, "month", "https://api.internal.com/alerts/budget", None, now_iso)
    )
    conn.execute(
        "INSERT OR IGNORE INTO alert_log (id, budget_id, triggered_at, current_spend, threshold, acknowledged, alert_type, message) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), budget_id, now_iso, 42.50, 50.00, 0, "budget", "Monthly spend has reached 85% of threshold ($42.50 of $50.00)")
    )

    # 4. Seed Nested Agent Workflow with Hierarchy (Root Span -> LLM Calls -> Tool Calls)
    root_span_id = str(uuid.uuid4())
    root_ts = now - 3600  # 1 hour ago
    
    # Root trace: Agent Workflow
    conn.execute("""
        INSERT OR REPLACE INTO traces (
            id, timestamp, provider, model, request_json, response_json, latency_ms,
            prompt_tokens, completion_tokens, status, error_message, user_id, parent_trace_id,
            root_trace_id, span_type, pinned, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        root_span_id, root_ts, "span", "customer_agent_workflow",
        json.dumps({"workflow": "support_resolution", "input": "Customer wants invoice for Q3"}),
        None, 2450, 0, 0, "ok", None, "usr_alice", None, root_span_id, "workflow", 1, "production,support"
    ))

    # Child 1: LLM call to classify
    child_1_id = str(uuid.uuid4())
    conn.execute("""
        INSERT OR REPLACE INTO traces (
            id, timestamp, provider, model, request_json, response_json, latency_ms,
            prompt_tokens, completion_tokens, status, error_message, user_id, parent_trace_id,
            root_trace_id, span_type, ttft_ms, pinned, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        child_1_id, root_ts + 50, "openai", "gpt-4o",
        json.dumps({"messages": [
            {"role": "system", "content": "You are a customer intent classifier."},
            {"role": "user", "content": "Please send me my invoice for Q3."}
        ], "temperature": 0.2}),
        json.dumps({"content": "Action needed: call get_invoice(customer_id='cust_987', quarter='Q3-2026')"}),
        680, 142, 24, "ok", None, "usr_alice", root_span_id, root_span_id, "llm_call", 210, 1, "production,classifier"
    ))

    # Child 2: Tool call to fetch invoice
    child_2_id = str(uuid.uuid4())
    conn.execute("""
        INSERT OR REPLACE INTO traces (
            id, timestamp, provider, model, request_json, response_json, latency_ms,
            prompt_tokens, completion_tokens, status, error_message, user_id, parent_trace_id,
            root_trace_id, span_type, tool_calls, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        child_2_id, root_ts + 800, "span", "tool:get_invoice",
        json.dumps({"quarter": "Q3-2026", "customer_id": "cust_987"}),
        json.dumps({"invoice_id": "INV-2026-987", "amount": 1450.00, "status": "paid", "pdf_url": "https://billing.example.com/inv-987.pdf"}),
        320, 0, 0, "ok", None, "usr_alice", root_span_id, root_span_id, "tool_execution",
        json.dumps([{"name": "get_invoice", "arguments": {"customer_id": "cust_987", "quarter": "Q3-2026"}}]),
        "production,tool"
    ))

    # Child 3: LLM call to draft reply (Claude 3.5 Sonnet)
    child_3_id = str(uuid.uuid4())
    conn.execute("""
        INSERT OR REPLACE INTO traces (
            id, timestamp, provider, model, request_json, response_json, latency_ms,
            prompt_tokens, completion_tokens, status, error_message, user_id, parent_trace_id,
            root_trace_id, span_type, pinned, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        child_3_id, root_ts + 1200, "anthropic", "claude-3-5-sonnet-20241022",
        json.dumps({"messages": [
            {"role": "user", "content": "Generate a polite email attaching invoice INV-2026-987 ($1,450.00, Paid) for Q3."}
        ], "max_tokens": 1000}),
        json.dumps({"content": "Hi there,\n\nHere is your Q3 invoice INV-2026-987 for $1,450.00 (Status: Paid).\nYou can download the PDF copy here: https://billing.example.com/inv-987.pdf\n\nBest regards,\nSupport Team"}),
        1100, 310, 68, "ok", None, "usr_alice", root_span_id, root_span_id, "llm_call", 0, "production,email"
    ))

    # 5. Seed diverse traces across providers (Gemini, Bedrock, Mistral, OpenAI)
    traces_data = [
        {
            "id": str(uuid.uuid4()),
            "timestamp": now - 1800,
            "provider": "google",
            "model": "gemini-1.5-pro",
            "request_json": json.dumps({"contents": [{"role": "user", "parts": [{"text": "Explain vector embeddings in 3 bullet points."}]}]}),
            "response_json": json.dumps({"content": "1. Numerical representations of words, sentences, or concepts.\n2. Preserves semantic relationships where similar concepts are geometrically close in vector space.\n3. Powers similarity search, RAG, and recommendation engines."}),
            "latency_ms": 740,
            "prompt_tokens": 18,
            "completion_tokens": 48,
            "status": "ok",
            "user_id": "usr_bob",
            "tags": "rag,education",
            "annotation": (1, "Great concise answer!")
        },
        {
            "id": str(uuid.uuid4()),
            "timestamp": now - 1200,
            "provider": "bedrock",
            "model": "anthropic.claude-3-5-sonnet-20241022-v2:0",
            "request_json": json.dumps({"messages": [{"role": "user", "content": "Write a Python script to check SQLite WAL checkpoint status."}]}),
            "response_json": json.dumps({"content": "```python\nimport sqlite3\n\nconn = sqlite3.connect('traces.db')\ncursor = conn.cursor()\nresult = cursor.execute('PRAGMA wal_checkpoint(PASSIVE);').fetchall()\nprint('Busy, Log, Checkpointed:', result)\nconn.close()\n```"}),
            "latency_ms": 890,
            "prompt_tokens": 28,
            "completion_tokens": 58,
            "status": "ok",
            "user_id": "usr_charlie",
            "tags": "database,infra",
            "annotation": (1, "Helpful code snippet")
        },
        {
            "id": str(uuid.uuid4()),
            "timestamp": now - 600,
            "provider": "openai",
            "model": "gpt-4o",
            "request_json": json.dumps({"messages": [{"role": "user", "content": "Generate 500 paragraphs of synthetic test data..."}]}),
            "response_json": None,
            "latency_ms": 2850,
            "prompt_tokens": 128000,
            "completion_tokens": None,
            "status": "error",
            "error_message": "RateLimitError: Request exceeded 30,000 TPM limit for gpt-4o",
            "user_id": "usr_dave",
            "tags": "load_test,stress",
            "annotation": (-1, "Hit rate limit, need exponential backoff")
        },
        {
            "id": str(uuid.uuid4()),
            "timestamp": now - 150,
            "provider": "mistral",
            "model": "mistral-large-latest",
            "request_json": json.dumps({"messages": [{"role": "user", "content": "Translate this legal terms clause into French."}]}),
            "response_json": json.dumps({"content": "Ces conditions générales régissent l'utilisation de notre plateforme logicielle..."}),
            "latency_ms": 520,
            "prompt_tokens": 180,
            "completion_tokens": 92,
            "status": "ok",
            "user_id": "usr_eva",
            "tags": "translation,legal",
            "annotation": None
        }
    ]

    for t in traces_data:
        anno = t.pop("annotation", None)
        conn.execute("""
            INSERT OR REPLACE INTO traces (
                id, timestamp, provider, model, request_json, response_json,
                latency_ms, prompt_tokens, completion_tokens, status, error_message,
                user_id, tags
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            t["id"], t["timestamp"], t["provider"], t["model"], t["request_json"],
            t["response_json"], t["latency_ms"], t["prompt_tokens"], t["completion_tokens"],
            t["status"], t.get("error_message"), t["user_id"], t["tags"]
        ))
        if anno:
            conn.execute("""
                INSERT OR REPLACE INTO annotations (id, trace_id, rating, note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (str(uuid.uuid4()), t["id"], anno[0], anno[1], now_iso, now_iso))

    conn.commit()
    conn.close()
    print("Seed complete! Added traces, spans, prompts, datasets, budgets, and annotations.")

if __name__ == "__main__":
    seed()
