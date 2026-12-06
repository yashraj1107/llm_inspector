"""Tests for non-blocking enqueue_event, rate-limited drop warnings, and stats()."""

import time

import pytest

import llm_inspector
from llm_inspector import queue_worker


def test_enqueue_full_queue_is_nonblocking_counts_dropped_and_rate_limits_warnings(
    monkeypatch, capsys
):
    # Ensure worker is stopped so queue drains nowhere (stalled worker simulation)
    queue_worker.reset_worker()
    monkeypatch.setattr(queue_worker, "_worker_thread", None)

    small_q = queue_worker.queue.Queue(maxsize=10)
    monkeypatch.setattr(queue_worker, "_event_queue", small_q)

    # Mock monotonic clock starting at t=100.0
    fake_clock = {"now": 100.0}
    monkeypatch.setattr(queue_worker.time, "monotonic", lambda: fake_clock["now"])

    # Fill the queue completely
    for i in range(10):
        llm_inspector.enqueue_event(
            {
                "id": f"fill-{i}",
                "timestamp": int(time.time()),
                "provider": "openai",
                "model": "gpt-4o",
                "request_json": "{}",
                "status": "ok",
            }
        )

    assert llm_inspector.stats() == {"queued": 10, "dropped": 0, "written": 0}

    # Attempt 50 more events onto a saturated queue — must complete in a few ms!
    t0 = time.perf_counter()
    for i in range(50):
        llm_inspector.enqueue_event(
            {
                "id": f"drop-{i}",
                "timestamp": int(time.time()),
                "provider": "openai",
                "model": "gpt-4o",
                "request_json": "{}",
                "status": "ok",
            }
        )
    elapsed_s = time.perf_counter() - t0

    assert elapsed_s < 0.25, f"enqueue_event blocked on full queue ({elapsed_s:.3f}s)"
    assert llm_inspector.stats() == {"queued": 10, "dropped": 50, "written": 0}

    err_first = capsys.readouterr().err
    assert err_first.count("WARNING: event queue is full") == 1

    # Drops within 60s window must not emit another warning
    fake_clock["now"] = 130.0
    llm_inspector.enqueue_event({"id": "drop-51", "timestamp": 1, "provider": "openai", "model": "gpt-4o", "request_json": "{}", "status": "ok"})
    assert capsys.readouterr().err == ""
    assert llm_inspector.stats()["dropped"] == 51

    # Advance past 60s cooldown -> emits second warning
    fake_clock["now"] = 161.0
    llm_inspector.enqueue_event({"id": "drop-52", "timestamp": 1, "provider": "openai", "model": "gpt-4o", "request_json": "{}", "status": "ok"})
    err_second = capsys.readouterr().err
    assert err_second.count("WARNING: event queue is full") == 1
    assert llm_inspector.stats() == {"queued": 10, "dropped": 52, "written": 0}

    # Flush queued events and verify written counter advances
    llm_inspector.flush(timeout=3.0)
    assert llm_inspector.stats() == {"queued": 10, "dropped": 52, "written": 10}
