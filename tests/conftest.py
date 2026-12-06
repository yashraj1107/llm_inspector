"""Shared pytest fixtures for test isolation."""

from pathlib import Path
import pytest

from llm_inspector import cli, config, queue_worker, storage


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip @pytest.mark.live tests by default unless explicitly opted in via `-m live`."""
    markexpr = getattr(config.option, "markexpr", "") or ""
    wants_live = "live" in markexpr and "not live" not in markexpr
    if wants_live:
        return
    skip_live = pytest.mark.skip(reason="live API test (opt in with: pytest -m live)")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def _isolate_inspector_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """
    Provide every test with a fresh temporary SQLite DB, cleared initialization
    cache, isolated config, and clean worker/queue state. Ensures no test touches
    the live ./llm_inspector_data/traces.db file.
    """
    queue_worker.reset_worker()

    monkeypatch.delenv("LLM_INSPECTOR_DB_PATH", raising=False)
    monkeypatch.delenv("LLM_INSPECTOR_CLI_DB_PATH", raising=False)
    saved_config = dict(config._config)
    config._config.clear()

    isolated_db = tmp_path / "traces.db"
    monkeypatch.setattr(storage, "_DB_PATH", isolated_db)
    monkeypatch.setattr(cli, "_DB_PATH", isolated_db)

    with storage._init_lock:
        storage._initialized_paths.clear()

    yield isolated_db

    queue_worker.reset_worker()
    config._config.clear()
    config._config.update(saved_config)
    with storage._init_lock:
        storage._initialized_paths.clear()


@pytest.fixture
def auto_inspector():
    """Activate llm_inspector worker and SDK patches inside a test context."""
    import llm_inspector

    llm_inspector.auto()
    yield
