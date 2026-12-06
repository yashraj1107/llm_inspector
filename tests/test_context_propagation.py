"""Tests for span context propagation across async tasks and thread boundaries."""

import asyncio
import concurrent.futures
import sqlite3
import threading
import unittest.mock as mock

import llm_inspector


def _fetch_traces_by_id() -> dict[str, dict]:
    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM traces").fetchall()
        return {r["id"]: dict(r) for r in rows}
    finally:
        conn.close()


def _make_mock_bedrock():
    mock_client = mock.MagicMock()
    mock_client.converse.return_value = {
        "output": {"message": {"content": [{"type": "text", "text": "ok"}]}},
        "usage": {"inputTokens": 3, "outputTokens": 2},
    }
    return llm_inspector.wrap_bedrock(mock_client)


async def test_context_propagates_across_asyncio_gather_and_create_task(auto_inspector):
    bedrock = _make_mock_bedrock()

    async def child_coro(label: str) -> str:
        with llm_inspector.span(f"child_{label}") as child:
            bedrock.converse(
                modelId="test-model",
                messages=[{"role": "user", "content": [{"text": label}]}],
            )
            return child.span_id

    with llm_inspector.span("root_async") as root:
        root_id = root.span_id
        with llm_inspector.span("branch_async") as branch:
            branch_id = branch.span_id
            gather_ids = await asyncio.gather(child_coro("g1"), child_coro("g2"))
            task = asyncio.create_task(child_coro("t1"))
            task_span_id = await task

    llm_inspector.flush(timeout=3.0)
    traces = _fetch_traces_by_id()

    for cid in (*gather_ids, task_span_id):
        row = traces[cid]
        assert row["parent_trace_id"] == branch_id
        assert row["root_trace_id"] == root_id

    child_calls = [r for r in traces.values() if r["provider"] == "bedrock"]
    assert len(child_calls) == 3
    for call_row in child_calls:
        assert call_row["parent_trace_id"] in (*gather_ids, task_span_id)
        assert call_row["root_trace_id"] == root_id


async def test_default_threads_do_not_propagate_context(auto_inspector):
    """Verify current Python behavior: raw threads/executors lose contextvars by default."""

    def worker_span(name: str) -> str:
        with llm_inspector.span(name) as child:
            return child.span_id

    with llm_inspector.span("parent_before_threads"):
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            tpe_child_id = pool.submit(worker_span, "raw_tpe").result()

        loop = asyncio.get_running_loop()
        exec_child_id = await loop.run_in_executor(None, worker_span, "raw_run_in_executor")

        thread_ids: list[str] = []
        t = threading.Thread(target=lambda: thread_ids.append(worker_span("raw_thread")))
        t.start()
        t.join()
        plain_thread_child_id = thread_ids[0]

    llm_inspector.flush(timeout=3.0)
    traces = _fetch_traces_by_id()

    for lost_id in (tpe_child_id, exec_child_id, plain_thread_child_id):
        assert traces[lost_id]["parent_trace_id"] is None
        assert traces[lost_id]["root_trace_id"] == lost_id


async def test_context_helpers_propagate_across_threads_and_executors(auto_inspector):
    bedrock = _make_mock_bedrock()

    def worker_fn(name: str) -> str:
        with llm_inspector.span(name) as child:
            bedrock.converse(
                modelId="test-model",
                messages=[{"role": "user", "content": [{"text": name}]}],
            )
            return child.span_id

    with llm_inspector.span("root_thread_parent") as root:
        root_id = root.span_id
        with llm_inspector.span("sub_parent") as sub:
            sub_id = sub.span_id

            # 1. ContextThreadPoolExecutor
            with llm_inspector.ContextThreadPoolExecutor(max_workers=2) as pool:
                ctpe_child_id = pool.submit(worker_fn, "ctx_pool").result()

            # 2. ThreadPoolExecutor.submit(llm_inspector.copy_context(fn))
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as raw_pool:
                copied_tpe_id = raw_pool.submit(
                    llm_inspector.copy_context(worker_fn), "copied_tpe"
                ).result()

            # 3. loop.run_in_executor(..., llm_inspector.copy_context(fn))
            loop = asyncio.get_running_loop()
            copied_exec_id = await loop.run_in_executor(
                None, llm_inspector.copy_context(worker_fn), "copied_exec"
            )

            # 4. threading.Thread(target=llm_inspector.copy_context(fn))
            t_out: list[str] = []
            t = threading.Thread(
                target=llm_inspector.copy_context(lambda: t_out.append(worker_fn("copied_thread")))
            )
            t.start()
            t.join()
            copied_thread_id = t_out[0]

    llm_inspector.flush(timeout=3.0)
    traces = _fetch_traces_by_id()

    expected_children = {ctpe_child_id, copied_tpe_id, copied_exec_id, copied_thread_id}
    for cid in expected_children:
        assert traces[cid]["parent_trace_id"] == sub_id
        assert traces[cid]["root_trace_id"] == root_id

    calls = [r for r in traces.values() if r["provider"] == "bedrock"]
    assert len(calls) == 4
    for call_row in calls:
        assert call_row["parent_trace_id"] in expected_children
        assert call_row["root_trace_id"] == root_id
