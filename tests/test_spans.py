"""Tests for sync/async span nesting, exceptions, and decorators."""

import asyncio
import sqlite3

import llm_inspector


def test_sync_and_async_spans():
    llm_inspector.start_worker()

    # 1. Sync nesting
    with llm_inspector.span("sync_outer") as outer:
        outer_id = outer.span_id
        with llm_inspector.span("sync_inner") as inner:
            inner_id = inner.span_id

    # 2. Async concurrent gather
    task_ids: dict[str, str] = {}

    async def task(name: str):
        with llm_inspector.span(f"async_outer_{name}") as outer:
            task_ids[f"outer_{name}"] = outer.span_id
            await asyncio.sleep(0.02)
            with llm_inspector.span(f"async_inner_{name}") as inner:
                task_ids[f"inner_{name}"] = inner.span_id
                await asyncio.sleep(0.02)

    async def run_tasks():
        await asyncio.gather(task("a"), task("b"))

    asyncio.run(run_tasks())

    # 3. Exception handling
    exception_span_id = None
    try:
        with llm_inspector.span("exc_span") as exc_span:
            exception_span_id = exc_span.span_id
            raise ValueError("Something went wrong!")
    except ValueError:
        pass

    # 4. Decorator usage
    @llm_inspector.span("decorator_sync")
    def sync_func():
        return "sync_func_result"

    @llm_inspector.span("decorator_async")
    async def async_func():
        return "async_func_result"

    assert sync_func() == "sync_func_result"
    assert asyncio.run(async_func()) == "async_func_result"

    llm_inspector.flush(timeout=3.0)

    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        outer_row = conn.execute("SELECT * FROM traces WHERE id = ?", (outer_id,)).fetchone()
        inner_row = conn.execute("SELECT * FROM traces WHERE id = ?", (inner_id,)).fetchone()
        assert outer_row is not None and inner_row is not None
        assert inner_row["parent_trace_id"] == outer_id
        assert inner_row["root_trace_id"] == outer_id

        outer_a_id = task_ids["outer_a"]
        inner_a_row = conn.execute("SELECT * FROM traces WHERE id = ?", (task_ids["inner_a"],)).fetchone()
        outer_b_id = task_ids["outer_b"]
        inner_b_row = conn.execute("SELECT * FROM traces WHERE id = ?", (task_ids["inner_b"],)).fetchone()
        assert inner_a_row["parent_trace_id"] == outer_a_id
        assert inner_a_row["root_trace_id"] == outer_a_id
        assert inner_b_row["parent_trace_id"] == outer_b_id
        assert inner_b_row["root_trace_id"] == outer_b_id
        assert inner_a_row["parent_trace_id"] != outer_b_id
        assert inner_b_row["parent_trace_id"] != outer_a_id

        exc_row = conn.execute("SELECT * FROM traces WHERE id = ?", (exception_span_id,)).fetchone()
        assert exc_row is not None
        assert exc_row["status"] == "error"
        assert exc_row["failure_type"] == "ValueError"
        assert exc_row["error_message"] == "Something went wrong!"

        sync_dec_row = conn.execute("SELECT * FROM traces WHERE model = 'decorator_sync'").fetchone()
        async_dec_row = conn.execute("SELECT * FROM traces WHERE model = 'decorator_async'").fetchone()
        assert sync_dec_row is not None and sync_dec_row["status"] == "ok"
        assert async_dec_row is not None and async_dec_row["status"] == "ok"
    finally:
        conn.close()
