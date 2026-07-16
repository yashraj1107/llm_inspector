"""
storage.py — SQLite schema and batch write logic for llm_inspector.

The DB file lives at ./llm_inspector_data/traces.db relative to wherever
the process is started. The directory is created automatically on first use.
"""

import os
import sqlite3
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_DB_DIR = Path("llm_inspector_data")
_DB_PATH = _DB_DIR / "traces.db"

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS traces (
    id                TEXT    PRIMARY KEY,
    timestamp         INTEGER NOT NULL,
    provider          TEXT    NOT NULL,
    model             TEXT    NOT NULL,
    request_json      TEXT    NOT NULL,
    response_json     TEXT,
    latency_ms        INTEGER,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    status            TEXT    NOT NULL CHECK(status IN ('ok', 'error')),
    error_message     TEXT,
    user_id           TEXT,
    tags               TEXT,
    root_trace_id     TEXT,
    span_type         TEXT,
    tool_calls        TEXT,
    ttft_ms           INTEGER,
    prompt_id         TEXT,
    prompt_version    INTEGER
);

CREATE TABLE IF NOT EXISTS model_pricing (
    model              TEXT PRIMARY KEY,
    provider           TEXT NOT NULL,
    prompt_price_per_1k     REAL,
    completion_price_per_1k REAL,
    last_verified      TEXT
);

CREATE TABLE IF NOT EXISTS prompts (
    id          TEXT PRIMARY KEY,  -- uuid4
    name        TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL      -- ISO datetime string
);

CREATE TABLE IF NOT EXISTS prompt_versions (
    id          TEXT PRIMARY KEY,  -- uuid4
    prompt_id   TEXT NOT NULL REFERENCES prompts(id),
    version     INTEGER NOT NULL,
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE(prompt_id, version)
);

CREATE TABLE IF NOT EXISTS datasets (
    id          TEXT PRIMARY KEY,  -- uuid4
    name        TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at  TEXT NOT NULL      -- ISO datetime string
);

CREATE TABLE IF NOT EXISTS dataset_items (
    id              TEXT PRIMARY KEY,  -- uuid4
    dataset_id      TEXT NOT NULL REFERENCES datasets(id),
    trace_id        TEXT,              -- nullable reference to trace
    input_json      TEXT NOT NULL,     -- frozen copy of request_json
    expected_output TEXT,              -- plain text expected output
    created_at      TEXT NOT NULL      -- ISO datetime string
);

CREATE TABLE IF NOT EXISTS eval_runs (
    id             TEXT PRIMARY KEY,  -- uuid4
    dataset_id     TEXT NOT NULL REFERENCES datasets(id),
    name           TEXT NOT NULL,
    model          TEXT,              -- model used for this eval run
    provider       TEXT,              -- provider used
    prompt_id      TEXT,              -- optional: which prompt version was tested
    prompt_version INTEGER,
    status         TEXT NOT NULL DEFAULT 'pending', -- pending/running/complete/failed
    started_at     TEXT NOT NULL,
    completed_at   TEXT,
    total_items    INTEGER DEFAULT 0,
    passed_items   INTEGER DEFAULT 0,
    failed_items   INTEGER DEFAULT 0,
    baseline_run_id TEXT
);

CREATE TABLE IF NOT EXISTS eval_results (
    id             TEXT PRIMARY KEY,  -- uuid4
    eval_run_id    TEXT NOT NULL REFERENCES eval_runs(id),
    item_id        TEXT NOT NULL REFERENCES dataset_items(id),
    trace_id       TEXT,              -- the new trace created during eval
    scorer_type    TEXT NOT NULL,     -- exact_match/contains/regex/llm_judge
    score          REAL,              -- 0.0 to 1.0
    passed         INTEGER NOT NULL DEFAULT 0,  -- 0 or 1
    rationale      TEXT,              -- explanation (mainly for llm_judge)
    created_at     TEXT NOT NULL      -- ISO datetime string
);

CREATE TABLE IF NOT EXISTS annotations (
    id          TEXT PRIMARY KEY,  -- uuid4
    trace_id    TEXT NOT NULL UNIQUE,  -- one annotation per trace
    rating      INTEGER NOT NULL,  -- 1 (thumbs up) or -1 (thumbs down)
    note        TEXT,              -- optional free text
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL      -- ISO datetime string
);

CREATE TABLE IF NOT EXISTS budgets (
    id              TEXT PRIMARY KEY,  -- uuid4
    scope_type      TEXT NOT NULL,  -- "global"/"provider"/"tag"/"user"
    scope_value     TEXT,           -- NULL for global, provider name for provider, tag string for tag, user_id for user
    threshold       REAL NOT NULL,  -- spend limit in USD
    period          TEXT NOT NULL,  -- "day"/"week"/"month"/"all_time"
    notify_webhook  TEXT,           -- webhook URL to POST to (nullable)
    notify_slack    TEXT,           -- Slack webhook URL (nullable)
    created_at      TEXT NOT NULL,
    UNIQUE(scope_type, scope_value, period)
);

CREATE TABLE IF NOT EXISTS alert_log (
    id              TEXT PRIMARY KEY,  -- uuid4
    budget_id       TEXT REFERENCES budgets(id),
    triggered_at    TEXT NOT NULL,
    current_spend   REAL NOT NULL,
    threshold       REAL NOT NULL,
    acknowledged    INTEGER DEFAULT 0,  -- 0 or 1
    alert_type      TEXT DEFAULT 'budget',
    message         TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_INSERT_SQL = """
INSERT OR IGNORE INTO traces (
    id, timestamp, provider, model,
    request_json, response_json,
    latency_ms, prompt_tokens, completion_tokens,
    status, error_message, user_id,
    parent_trace_id, failure_type, pinned, tags,
    root_trace_id, span_type, tool_calls, ttft_ms,
    prompt_id, prompt_version, redacted
) VALUES (
    :id, :timestamp, :provider, :model,
    :request_json, :response_json,
    :latency_ms, :prompt_tokens, :completion_tokens,
    :status, :error_message, :user_id,
    :parent_trace_id, :failure_type, :pinned, :tags,
    :root_trace_id, :span_type, :tool_calls, :ttft_ms,
    :prompt_id, :prompt_version, :redacted
);
"""

# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def get_connection() -> sqlite3.Connection:
    """
    Return a new SQLite connection, creating the directory and schema on
    first call.  WAL journal mode gives better concurrent read performance.
    """
    _DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(_CREATE_TABLE_SQL)
    
    # Feature 0: Schema Upgrades
    for alter_sql in [
        "ALTER TABLE traces ADD COLUMN parent_trace_id TEXT;",
        "ALTER TABLE traces ADD COLUMN failure_type TEXT;",
        "ALTER TABLE traces ADD COLUMN pinned INTEGER DEFAULT 0;",
        "ALTER TABLE traces ADD COLUMN tags TEXT;",
        "ALTER TABLE traces ADD COLUMN user_id TEXT;",
        "ALTER TABLE traces ADD COLUMN root_trace_id TEXT;",
        "ALTER TABLE traces ADD COLUMN span_type TEXT;",
        "ALTER TABLE traces ADD COLUMN tool_calls TEXT;",
        "ALTER TABLE traces ADD COLUMN ttft_ms INTEGER;",
        "ALTER TABLE traces ADD COLUMN prompt_id TEXT;",
        "ALTER TABLE traces ADD COLUMN prompt_version INTEGER;",
        "ALTER TABLE eval_runs ADD COLUMN baseline_run_id TEXT;",
        "ALTER TABLE alert_log ADD COLUMN alert_type TEXT DEFAULT 'budget';",
        "ALTER TABLE traces ADD COLUMN redacted INTEGER DEFAULT 0;"
    ]:
        try:
            conn.execute(alter_sql)
        except sqlite3.OperationalError:
            pass  # Ignore if column already exists

    _ensure_pricing_seeded(conn)
    _ensure_settings_seeded(conn)
    conn.commit()
    return conn

def _ensure_settings_seeded(conn: sqlite3.Connection) -> None:
    import datetime
    now_iso = datetime.datetime.utcnow().isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO settings (key, value, updated_at) "
        "VALUES ('retention_days', '90', ?)",
        (now_iso,)
    )

def _ensure_pricing_seeded(conn: sqlite3.Connection) -> None:
    count = conn.execute("SELECT COUNT(*) FROM model_pricing").fetchone()[0]
    if count > 0:
        return
        
    import datetime
    from llm_inspector.pricing import PRICING
    
    now_iso = datetime.datetime.utcnow().isoformat()
    
    for model, costs in PRICING.items():
        provider = "unknown"
        if "gpt" in model or "o1" in model:
            provider = "openai"
        elif "claude" in model:
            provider = "anthropic"
        elif "gemini" in model:
            provider = "gemini"
        elif "deepseek" in model:
            provider = "deepseek"
            
        conn.execute(
            '''INSERT INTO model_pricing 
               (model, provider, prompt_price_per_1k, completion_price_per_1k, last_verified)
               VALUES (?, ?, ?, ?, ?)''',
            (model, provider, costs["prompt"], costs["completion"], now_iso)
        )


def write_batch(conn: sqlite3.Connection, events: list[dict]) -> None:
    """
    Write *events* to the traces table in a single transaction.

    Missing keys in each event dict are silently coerced to None so that
    partially-formed events don't crash the worker.
    """
    rows = [_coerce(e) for e in events]
    with conn:
        conn.executemany(_INSERT_SQL, rows)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_COLUMNS = (
    "id", "timestamp", "provider", "model",
    "request_json", "response_json",
    "latency_ms", "prompt_tokens", "completion_tokens",
    "status", "error_message", "user_id",
    "parent_trace_id", "failure_type", "pinned", "tags",
    "root_trace_id", "span_type", "tool_calls", "ttft_ms",
    "prompt_id", "prompt_version", "redacted"
)


def _coerce(event: dict) -> dict:
    """Return a dict that contains exactly the keys the INSERT statement needs."""
    d = {col: event.get(col) for col in _COLUMNS}
    if d.get("pinned") is None:
        d["pinned"] = 0
    if d.get("redacted") is None:
        d["redacted"] = 0
    return d


def db_path() -> Path:
    """Return the resolved path to the SQLite file (useful for tests)."""
    return _DB_PATH
