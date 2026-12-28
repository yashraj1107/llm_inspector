"""Tests for configurable db_path, CLI --db flag, precedence, and test isolation."""

import os
import sys
import time
import types
from pathlib import Path
from unittest import mock

import pytest

import llm_inspector
from llm_inspector import cli, storage


def test_conftest_isolates_tests_away_from_repo_db():
    live_repo_db = (Path.cwd() / "llm_inspector_data" / "traces.db").resolve()
    assert llm_inspector.db_path().resolve() != live_repo_db


def test_default_db_path_when_no_overrides(monkeypatch):
    monkeypatch.delenv("LLM_INSPECTOR_DB_PATH", raising=False)
    monkeypatch.delenv("LLM_INSPECTOR_CLI_DB_PATH", raising=False)
    monkeypatch.setattr(storage, "_DB_PATH", storage._DEFAULT_DB_PATH)
    assert llm_inspector.db_path() == Path("llm_inspector_data") / "traces.db"


def test_db_path_precedence_and_call_time_resolution(tmp_path: Path, monkeypatch):
    env_db = tmp_path / "env.db"
    cli_db = tmp_path / "cli.db"
    cfg_db = tmp_path / "cfg.db"

    # 1. Default (fixture sets storage._DB_PATH)
    initial_db = llm_inspector.db_path()
    assert initial_db.parent == tmp_path

    # 2. LLM_INSPECTOR_DB_PATH overrides default at call time (without re-import)
    monkeypatch.setenv("LLM_INSPECTOR_DB_PATH", str(env_db))
    assert llm_inspector.db_path() == env_db

    # 3. CLI --db (LLM_INSPECTOR_CLI_DB_PATH) overrides env var
    monkeypatch.setenv("LLM_INSPECTOR_CLI_DB_PATH", str(cli_db))
    assert llm_inspector.db_path() == cli_db
    assert cli._resolve_db_path(str(cli_db)) == cli_db

    # 4. configure(db_path=...) overrides --db and env var
    llm_inspector.configure(db_path=cfg_db)
    assert llm_inspector.db_path() == cfg_db
    assert cli._resolve_db_path(str(cli_db)) == cfg_db


def test_worker_switches_to_configured_db_after_auto(tmp_path: Path):
    first_db = tmp_path / "first.db"
    second_db = tmp_path / "second.db"

    llm_inspector.configure(db_path=first_db)
    llm_inspector.auto()

    llm_inspector.enqueue_event(
        {
            "id": "evt-first",
            "timestamp": int(time.time()),
            "provider": "openai",
            "model": "gpt-4o",
            "request_json": "{}",
            "status": "ok",
        }
    )
    llm_inspector.flush(timeout=3.0)

    # Reconfigure db_path AFTER worker started
    llm_inspector.configure(db_path=second_db)
    llm_inspector.enqueue_event(
        {
            "id": "evt-second",
            "timestamp": int(time.time()),
            "provider": "openai",
            "model": "gpt-4o",
            "request_json": "{}",
            "status": "ok",
        }
    )
    llm_inspector.flush(timeout=3.0)

    import sqlite3

    with sqlite3.connect(str(first_db)) as c1:
        ids1 = [r[0] for r in c1.execute("SELECT id FROM traces").fetchall()]
    with sqlite3.connect(str(second_db)) as c2:
        ids2 = [r[0] for r in c2.execute("SELECT id FROM traces").fetchall()]

    assert ids1 == ["evt-first"]
    assert ids2 == ["evt-second"]


def _seed_two_traces(db_file: Path) -> None:
    storage._initialized_paths.clear()
    os.environ["LLM_INSPECTOR_DB_PATH"] = str(db_file)
    conn = storage.get_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO traces (id, timestamp, provider, model, request_json, response_json, latency_ms, status)
                VALUES (?, ?, 'openai', 'gpt-4o', '{"prompt": "hi"}', '{"content": "ok"}', 42, 'ok')
                """,
                ("cli-trace-1111", int(time.time())),
            )
    finally:
        conn.close()


def test_cli_db_flag_supported_on_every_command(tmp_path: Path, monkeypatch, capsys):
    target_db = tmp_path / "cli_target.db"
    other_env_db = tmp_path / "other_env.db"
    _seed_two_traces(target_db)
    monkeypatch.setenv("LLM_INSPECTOR_DB_PATH", str(other_env_db))

    # 1. list --db PATH overrides LLM_INSPECTOR_DB_PATH
    monkeypatch.setattr(sys, "argv", ["llm-inspector", "list", "--db", str(target_db)])
    cli.main()
    out = capsys.readouterr().out
    assert "cli-trac" in out

    # 2. show --db PATH
    monkeypatch.setattr(sys, "argv", ["llm-inspector", "show", "--db", str(target_db), "cli-trace"])
    cli.main()
    out = capsys.readouterr().out
    assert "cli-trace-1111" in out

    # 3. purge --db PATH --dry-run
    monkeypatch.setattr(
        sys, "argv", ["llm-inspector", "purge", "--db", str(target_db), "--days", "1", "--dry-run"]
    )
    cli.main()
    out = capsys.readouterr().out
    assert "Retention policy: 1 days" in out

    # 4. clear --db PATH --yes
    monkeypatch.setattr(sys, "argv", ["llm-inspector", "clear", "--db", str(target_db), "--yes"])
    cli.main()
    out = capsys.readouterr().out
    assert "Deleted 1 trace(s)" in out

    # 5. ui --db PATH passes resolved CLI path and never launches real uvicorn
    called = {}
    fake_uvicorn = types.SimpleNamespace(
        run=lambda app_str, host, port, log_level: called.update(
            {"app": app_str, "host": host, "port": port}
        )
    )
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setattr(
        sys,
        "argv",
        ["llm-inspector", "ui", "--db", str(target_db), "--no-browser", "--port", "9876"],
    )
    cli.main()
    assert called["port"] == 9876
    assert llm_inspector.db_path() == target_db

    # other_env_db was never created because --db took precedence
    assert not other_env_db.exists()
