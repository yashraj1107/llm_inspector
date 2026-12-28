"""
storage.py — SQLite schema, migrations, and batch write logic for llm_inspector.

The DB file lives at ./llm_inspector_data/traces.db relative to wherever
the process is started. The directory is created automatically on first use.
"""

import os
import sqlite3
import threading
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths & one-time initialization state
# ---------------------------------------------------------------------------

_DEFAULT_DB_PATH = Path("llm_inspector_data") / "traces.db"
_DB_PATH = _DEFAULT_DB_PATH

_SCHEMA_VERSION = 1

_init_lock = threading.Lock()
_initialized_paths: set[Path] = set()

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
    tags              TEXT,
    root_trace_id     TEXT,
    span_type         TEXT,
    tool_calls        TEXT,
    ttft_ms           INTEGER,
    prompt_id         TEXT,
    prompt_version    INTEGER,
    parent_trace_id   TEXT,
    failure_type      TEXT,
    pinned            INTEGER DEFAULT 0,
    redacted          INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS model_pricing (
    model                   TEXT PRIMARY KEY,
    provider                TEXT NOT NULL,
    prompt_price_per_1k     REAL,
    completion_price_per_1k REAL,
    last_verified           TEXT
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
    id              TEXT PRIMARY KEY,  -- uuid4
    dataset_id      TEXT NOT NULL REFERENCES datasets(id),
    name            TEXT NOT NULL,
    model           TEXT,              -- model used for this eval run
    provider        TEXT,              -- provider used
    prompt_id       TEXT,              -- optional: which prompt version was tested
    prompt_version  INTEGER,
    status          TEXT NOT NULL DEFAULT 'pending', -- pending/running/complete/failed
    started_at      TEXT NOT NULL,
    completed_at    TEXT,
    total_items     INTEGER DEFAULT 0,
    passed_items    INTEGER DEFAULT 0,
    failed_items    INTEGER DEFAULT 0,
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
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

_CREATE_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_traces_timestamp ON traces(timestamp);
CREATE INDEX IF NOT EXISTS idx_traces_root_trace_id ON traces(root_trace_id);
CREATE INDEX IF NOT EXISTS idx_traces_parent_trace_id ON traces(parent_trace_id);
CREATE INDEX IF NOT EXISTS idx_traces_status_timestamp ON traces(status, timestamp);
"""

# Missing-column upgrades for databases created before PRAGMA user_version tracking
_MIGRATION_V1_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "traces": [
        ("parent_trace_id", "TEXT"),
        ("failure_type", "TEXT"),
        ("pinned", "INTEGER DEFAULT 0"),
        ("tags", "TEXT"),
        ("user_id", "TEXT"),
        ("root_trace_id", "TEXT"),
        ("span_type", "TEXT"),
        ("tool_calls", "TEXT"),
        ("ttft_ms", "INTEGER"),
        ("prompt_id", "TEXT"),
        ("prompt_version", "INTEGER"),
        ("redacted", "INTEGER DEFAULT 0"),
    ],
    "eval_runs": [
        ("baseline_run_id", "TEXT"),
    ],
    "alert_log": [
        ("alert_type", "TEXT DEFAULT 'budget'"),
    ],
}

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
# Internal migration & initialization helpers
# ---------------------------------------------------------------------------


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table});").fetchall()
    return {row[1] for row in rows}


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply versioned schema migrations using PRAGMA user_version."""
    version = conn.execute("PRAGMA user_version;").fetchone()[0]
    if version >= _SCHEMA_VERSION:
        return

    if version < 1:
        conn.executescript(_CREATE_TABLE_SQL)
        for table, columns in _MIGRATION_V1_COLUMNS.items():
            existing = _existing_columns(conn, table)
            for col_name, col_def in columns:
                if col_name not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def};")
        conn.executescript(_CREATE_INDEXES_SQL)
        _ensure_pricing_seeded(conn)
        _ensure_settings_seeded(conn)
        conn.execute("PRAGMA user_version = 1;")
        conn.commit()


def _init_db(conn: sqlite3.Connection) -> None:
    """Initialize WAL mode, run pending migrations, and seed defaults."""
    conn.execute("PRAGMA journal_mode = WAL;")
    _apply_migrations(conn)


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def _enforce_posix_permissions(db_path: Path, *, include_db_file: bool = True) -> None:
    """
    On POSIX platforms, restrict the data directory to 0700 and the SQLite
    database (and WAL/SHM sidecars, if present) to 0600. Silently no-ops on
    non-POSIX platforms such as Windows.
    """
    if os.name != "posix":
        return

    try:
        if db_path.parent.exists():
            os.chmod(db_path.parent, 0o700)
        if include_db_file:
            for candidate in (
                db_path,
                Path(f"{db_path}-wal"),
                Path(f"{db_path}-shm"),
            ):
                if candidate.exists():
                    os.chmod(candidate, 0o600)
    except OSError:
        pass


def get_connection() -> sqlite3.Connection:
    """
    Return a new SQLite connection configured with timeout, busy_timeout, WAL
    mode, and synchronous=NORMAL. Schema creation, migrations, and seeding
    run once per resolved DB path.
    """
    resolved_path = db_path().resolve()
    resolved_path.parent.mkdir(parents=True, exist_ok=True)

    if resolved_path in _initialized_paths and resolved_path.exists():
        conn = sqlite3.connect(str(resolved_path), timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    with _init_lock:
        _enforce_posix_permissions(resolved_path, include_db_file=False)
        conn = sqlite3.connect(str(resolved_path), timeout=30.0, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
        if resolved_path not in _initialized_paths or version < _SCHEMA_VERSION:
            _init_db(conn)
            _initialized_paths.add(resolved_path)
        _enforce_posix_permissions(resolved_path, include_db_file=True)
        return conn


def _ensure_settings_seeded(conn: sqlite3.Connection) -> None:
    from llm_inspector._time import utcnow_naive

    now_iso = utcnow_naive().isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO settings (key, value, updated_at) "
        "VALUES ('retention_days', '90', ?)",
        (now_iso,)
    )


def _ensure_pricing_seeded(conn: sqlite3.Connection) -> None:
    count = conn.execute("SELECT COUNT(*) FROM model_pricing").fetchone()[0]
    if count > 0:
        return

    from llm_inspector._time import utcnow_naive
    from llm_inspector.pricing import PRICING

    now_iso = utcnow_naive().isoformat()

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
    """
    Resolve the SQLite database path at call time.

    Precedence:
    1. ``llm_inspector.configure(db_path=...)``
    2. CLI ``--db PATH`` (propagated via ``LLM_INSPECTOR_CLI_DB_PATH``)
    3. ``LLM_INSPECTOR_DB_PATH`` environment variable
    4. ``storage._DB_PATH`` (default: ``llm_inspector_data/traces.db``)
    """
    from llm_inspector import config as _config_mod

    cfg_val = _config_mod.get("db_path")
    if cfg_val is not None and str(cfg_val).strip():
        return Path(str(cfg_val))

    cli_val = os.environ.get("LLM_INSPECTOR_CLI_DB_PATH", "").strip()
    if cli_val:
        return Path(cli_val)

    env_val = os.environ.get("LLM_INSPECTOR_DB_PATH", "").strip()
    if env_val:
        return Path(env_val)

    return _DB_PATH
