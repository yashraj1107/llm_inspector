"""Tests for SQLite one-time path-keyed init, migrations, PRAGMAs, and indexes (Task 3)."""

import sqlite3
import threading
from pathlib import Path

from llm_inspector import storage


def test_init_runs_once_per_path_and_separate_for_second_path(tmp_path: Path, monkeypatch):
    db1 = tmp_path / "one" / "traces.db"
    db2 = tmp_path / "two" / "traces.db"

    init_calls: list[Path] = []
    real_init_db = storage._init_db

    def spy_init_db(conn):
        init_calls.append(storage._DB_PATH.resolve())
        return real_init_db(conn)

    monkeypatch.setattr(storage, "_init_db", spy_init_db)

    # Path 1: multiple connections -> init runs exactly once
    monkeypatch.setattr(storage, "_DB_PATH", db1)
    for _ in range(4):
        c = storage.get_connection()
        c.close()
    assert init_calls == [db1.resolve()]

    # Path 2: gets its own one-time init
    monkeypatch.setattr(storage, "_DB_PATH", db2)
    for _ in range(3):
        c = storage.get_connection()
        c.close()
    assert init_calls == [db1.resolve(), db2.resolve()]


def test_pragmas_and_indexes_configured(tmp_path: Path, monkeypatch):
    db = tmp_path / "pragmas.db"
    monkeypatch.setattr(storage, "_DB_PATH", db)

    conn = storage.get_connection()
    try:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        busy_timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        synchronous = conn.execute("PRAGMA synchronous;").fetchone()[0]
        user_version = conn.execute("PRAGMA user_version;").fetchone()[0]

        assert journal_mode.lower() == "wal"
        assert busy_timeout == 30000
        # SQLite synchronous=NORMAL corresponds to integer value 1
        assert synchronous == 1
        assert user_version == 1

        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'traces';"
            ).fetchall()
        }
        assert {
            "idx_traces_timestamp",
            "idx_traces_root_trace_id",
            "idx_traces_parent_trace_id",
            "idx_traces_status_timestamp",
        }.issubset(indexes)
    finally:
        conn.close()


def test_old_schema_db_upgrades_cleanly_without_data_loss(tmp_path: Path, monkeypatch):
    old_db = tmp_path / "legacy.db"

    # Create a legacy v0.1 database with minimal columns and user_version = 0
    raw = sqlite3.connect(str(old_db))
    raw.execute(
        """
        CREATE TABLE traces (
            id                TEXT PRIMARY KEY,
            timestamp         INTEGER NOT NULL,
            provider          TEXT NOT NULL,
            model             TEXT NOT NULL,
            request_json      TEXT NOT NULL,
            response_json     TEXT,
            latency_ms        INTEGER,
            prompt_tokens     INTEGER,
            completion_tokens INTEGER,
            status            TEXT NOT NULL CHECK(status IN ('ok', 'error')),
            error_message     TEXT
        );
        """
    )
    raw.execute(
        """
        INSERT INTO traces (
            id, timestamp, provider, model, request_json, response_json,
            latency_ms, prompt_tokens, completion_tokens, status, error_message
        ) VALUES (
            'legacy-trace-1', 1700000000, 'openai', 'gpt-4o',
            '{"messages": []}', '{"content": "hi"}',
            120, 10, 5, 'ok', NULL
        );
        """
    )
    raw.commit()
    assert raw.execute("PRAGMA user_version;").fetchone()[0] == 0
    raw.close()

    monkeypatch.setattr(storage, "_DB_PATH", old_db)
    conn = storage.get_connection()
    try:
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 1

        cols = {row[1] for row in conn.execute("PRAGMA table_info(traces);").fetchall()}
        for expected_col in [
            "parent_trace_id",
            "root_trace_id",
            "failure_type",
            "pinned",
            "tags",
            "user_id",
            "span_type",
            "tool_calls",
            "ttft_ms",
            "prompt_id",
            "prompt_version",
            "redacted",
        ]:
            assert expected_col in cols

        row = conn.execute(
            "SELECT id, provider, model, pinned, redacted FROM traces WHERE id = 'legacy-trace-1'"
        ).fetchone()
        assert row == ("legacy-trace-1", "openai", "gpt-4o", 0, 0)

        # Ensure new tables and seeds were created too
        pricing_count = conn.execute("SELECT COUNT(*) FROM model_pricing").fetchone()[0]
        assert pricing_count > 0
        retention = conn.execute(
            "SELECT value FROM settings WHERE key = 'retention_days'"
        ).fetchone()
        assert retention is not None
    finally:
        conn.close()


def test_concurrent_get_connection_initializes_once(tmp_path: Path, monkeypatch):
    db = tmp_path / "concurrent.db"
    monkeypatch.setattr(storage, "_DB_PATH", db)

    init_count = 0
    count_lock = threading.Lock()
    real_init_db = storage._init_db

    def counting_init(conn):
        nonlocal init_count
        with count_lock:
            init_count += 1
        return real_init_db(conn)

    monkeypatch.setattr(storage, "_init_db", counting_init)

    errors = []

    def worker():
        try:
            c = storage.get_connection()
            c.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert init_count == 1


def test_deleted_db_while_in_initialized_paths_reinitializes(tmp_path: Path, monkeypatch):
    db = tmp_path / "ephemeral.db"
    monkeypatch.setattr(storage, "_DB_PATH", db)

    conn1 = storage.get_connection()
    conn1.execute("SELECT COUNT(*) FROM traces").fetchone()
    conn1.close()

    resolved = db.resolve()
    assert resolved in storage._initialized_paths

    # Delete the DB file (and any WAL/SHM sidecars) while path remains cached
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db) + suffix)
        if p.exists():
            p.unlink()

    assert not db.exists()
    assert resolved in storage._initialized_paths

    # Next get_connection() must re-initialize instead of failing with "no such table"
    conn2 = storage.get_connection()
    try:
        count = conn2.execute("SELECT COUNT(*) FROM traces").fetchone()[0]
        assert count == 0
        assert conn2.execute("PRAGMA user_version;").fetchone()[0] == 1
    finally:
        conn2.close()
