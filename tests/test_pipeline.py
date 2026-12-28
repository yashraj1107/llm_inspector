"""End-to-end smoke test for llm_inspector queue_worker -> SQLite pipeline."""

import sqlite3

from llm_inspector import db_path, enqueue_event, flush, start_worker

try:
    from tests.demo_data import generate_demo_events
except ImportError:  # pragma: no cover - fallback when run from tests/ directly
    from demo_data import generate_demo_events


def test_pipeline_smoke() -> None:
    start_worker()
    start_worker()  # idempotent no-op

    db = db_path()
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        # Ensure schema exists before baseline query
        from llm_inspector.storage import get_connection

        init_conn = get_connection()
        init_conn.close()

        demo_count_before = conn.execute(
            "SELECT COUNT(*) FROM traces WHERE tags LIKE '%demo%'"
        ).fetchone()[0]

        n_events = 50
        for event in generate_demo_events(n_events):
            enqueue_event(event)

        flush(timeout=3.0)

        demo_count_after = conn.execute(
            "SELECT COUNT(*) FROM traces WHERE tags LIKE '%demo%'"
        ).fetchone()[0]
        assert demo_count_after - demo_count_before == n_events
    finally:
        conn.close()
