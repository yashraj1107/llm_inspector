"""
queue_worker.py — In-memory queue, background worker thread, and public API
for llm_inspector.

Public surface:
    start_worker()              — idempotent; starts the daemon thread once
    enqueue_event(dict)         — non-blocking put_nowait; drops & counts if full
    flush_worker(timeout=3.0)   — drains queue and writes synchronously, bounded by timeout
    get_stats()                 — thread-safe snapshot of queued/dropped/written counters
"""

import atexit
import queue
import sys
import threading
import time

from llm_inspector.storage import db_path, get_connection, write_batch

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

_QUEUE_MAX_SIZE             = 10_000   # bound the in-memory queue
_DROP_WARN_INTERVAL_S       = 60.0     # min seconds between queue-full stderr warnings
_BATCH_SIZE                 = 20       # max rows per SQLite transaction
_BATCH_WINDOW               = 1.0      # max seconds to wait before flushing a partial batch
_POLL_TIMEOUT               = 0.05     # how long worker blocks on each queue.get call
_ANOMALY_CHECK_INTERVAL_S   = 60.0     # min seconds between anomaly check runs
_RETENTION_CHECK_INTERVAL_S = 60.0     # min seconds between retention check runs

# ---------------------------------------------------------------------------
# Module-level singletons
# ---------------------------------------------------------------------------

_event_queue: queue.Queue = queue.Queue(maxsize=_QUEUE_MAX_SIZE)
_worker_thread: threading.Thread | None = None
_worker_lock = threading.Lock()   # protects start_worker idempotency check
_stop_event = threading.Event()
_atexit_registered: bool = False

_stats_lock = threading.Lock()
_queued_count: int = 0
_dropped_count: int = 0
_written_count: int = 0
_last_drop_warn: float | None = None

_flush_cond = threading.Condition()
_flush_req_seq: int = 0
_flush_ack_seq: int = 0

_last_anomaly_check: float | None = None
_last_retention_check: float | None = None

# ---------------------------------------------------------------------------
# Background worker
# ---------------------------------------------------------------------------


def _drain_queue_nowait(batch: list[dict], deadline: float | None = None) -> None:
    """Drain all currently queued events into *batch* without blocking."""
    while True:
        if deadline is not None and time.monotonic() >= deadline:
            break
        try:
            event = _event_queue.get_nowait()
            batch.append(event)
            _event_queue.task_done()
        except queue.Empty:
            break


def _ensure_conn_for_current_path(conn, active_path):
    """Open (or re-open) the worker SQLite connection when db_path() changes."""
    target_path = db_path().resolve()
    if conn is not None and active_path == target_path:
        return conn, active_path
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        new_conn = get_connection()
        return new_conn, target_path
    except Exception as exc:  # noqa: BLE001
        print(
            f"[llm_inspector] WARNING: background worker failed to open SQLite DB: {exc}",
            file=sys.stderr,
        )
        return None, None


def _worker_loop() -> None:
    """
    Drain the queue continuously, batching events for efficient SQLite writes.

    Strategy
    --------
    - Accumulate up to _BATCH_SIZE items *or* wait at most _BATCH_WINDOW seconds
      before flushing, whichever comes first.
    - Respond promptly to flush_worker() requests via _flush_cond.
    - Open the SQLite connection lazily and refresh if db_path() changes.
    - If a write fails, log a warning and carry on — never crash.
    """
    global _flush_ack_seq  # noqa: PLW0603

    conn = None
    active_path = None
    batch: list[dict] = []
    deadline = time.monotonic() + _BATCH_WINDOW

    try:
        while not _stop_event.is_set():
            with _flush_cond:
                pending_seq = _flush_req_seq
                needs_flush = pending_seq > _flush_ack_seq

            if needs_flush:
                _drain_queue_nowait(batch)
                if batch:
                    conn, active_path = _ensure_conn_for_current_path(conn, active_path)
                    if conn is not None:
                        _flush(conn, batch)
                batch = []
                deadline = time.monotonic() + _BATCH_WINDOW
                with _flush_cond:
                    _flush_ack_seq = pending_seq
                    _flush_cond.notify_all()
                continue

            time_remaining = deadline - time.monotonic()

            if time_remaining <= 0:
                if batch:
                    conn, active_path = _ensure_conn_for_current_path(conn, active_path)
                    if conn is not None:
                        _flush(conn, batch)
                    batch = []
                deadline = time.monotonic() + _BATCH_WINDOW
                continue

            try:
                event = _event_queue.get(block=True, timeout=min(_POLL_TIMEOUT, time_remaining))
                batch.append(event)
                _event_queue.task_done()
            except queue.Empty:
                pass

            if len(batch) >= _BATCH_SIZE:
                conn, active_path = _ensure_conn_for_current_path(conn, active_path)
                if conn is not None:
                    _flush(conn, batch)
                batch = []
                deadline = time.monotonic() + _BATCH_WINDOW
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def _flush(conn, batch: list[dict]) -> None:
    """Write *batch* to SQLite; swallow and log any exception."""
    global _last_anomaly_check, _last_retention_check, _written_count  # noqa: PLW0603
    if not batch:
        return
    try:
        write_batch(conn, batch)
    except Exception as exc:  # noqa: BLE001
        print(
            f"[llm_inspector] WARNING: SQLite write failed for {len(batch)} event(s): {exc}",
            file=sys.stderr,
        )
        return

    with _stats_lock:
        _written_count += len(batch)

    # Budget check after successful write — fail-open (network I/O is offloaded)
    try:
        from llm_inspector.budgets import check_budgets
        check_budgets()
    except Exception:
        pass

    now_mono = time.monotonic()

    # Anomaly check throttled to at most once per _ANOMALY_CHECK_INTERVAL_S
    if _last_anomaly_check is None or (now_mono - _last_anomaly_check) >= _ANOMALY_CHECK_INTERVAL_S:
        _last_anomaly_check = now_mono
        try:
            from llm_inspector.anomalies import run_anomaly_checks
            run_anomaly_checks()
        except Exception:
            pass

    # Retention check throttled to at most once per _RETENTION_CHECK_INTERVAL_S
    if _last_retention_check is None or (now_mono - _last_retention_check) >= _RETENTION_CHECK_INTERVAL_S:
        _last_retention_check = now_mono
        try:
            from llm_inspector.retention import run_retention_check
            run_retention_check()
        except Exception:
            pass

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def start_worker() -> None:
    """
    Start the background worker thread and register the atexit flush hook once.

    Idempotent — safe to call multiple times; only one thread is ever created.
    The thread is a daemon so it exits automatically when the main process ends.
    """
    global _worker_thread, _atexit_registered  # noqa: PLW0603

    with _worker_lock:
        if not _atexit_registered:
            atexit.register(flush_worker)
            _atexit_registered = True

        if _worker_thread is not None and _worker_thread.is_alive():
            return  # already running

        _stop_event.clear()
        _worker_thread = threading.Thread(
            target=_worker_loop,
            name="llm_inspector_worker",
            daemon=True,
        )
        _worker_thread.start()


def reset_worker(timeout: float = 2.0) -> None:
    """Stop the background worker thread and reset queue/throttle state (for tests)."""
    global _worker_thread, _flush_req_seq, _flush_ack_seq  # noqa: PLW0603
    global _last_anomaly_check, _last_retention_check  # noqa: PLW0603
    global _queued_count, _dropped_count, _written_count, _last_drop_warn  # noqa: PLW0603

    with _worker_lock:
        thread = _worker_thread
        _stop_event.set()
        _worker_thread = None

    with _flush_cond:
        _flush_cond.notify_all()

    if isinstance(thread, threading.Thread) and thread.is_alive():
        thread.join(timeout=timeout)

    _stop_event.clear()

    # Clear any remaining events without writing to disk
    if hasattr(_event_queue, "get_nowait"):
        while True:
            try:
                _event_queue.get_nowait()
                _event_queue.task_done()
            except queue.Empty:
                break

    with _flush_cond:
        _flush_req_seq = 0
        _flush_ack_seq = 0

    _last_anomaly_check = None
    _last_retention_check = None
    with _stats_lock:
        _queued_count = 0
        _dropped_count = 0
        _written_count = 0
        _last_drop_warn = None


def flush_worker(timeout: float = 3.0) -> None:
    """
    Drain the queue and write remaining events synchronously, bounded by *timeout*.

    Safe to call even if start_worker() was never called or the DB is unavailable
    (logs a warning to stderr and never raises).
    """
    global _flush_req_seq  # noqa: PLW0603
    try:
        timeout = max(0.0, float(timeout))
        deadline = time.monotonic() + timeout

        with _worker_lock:
            worker_alive = _worker_thread is not None and _worker_thread.is_alive()

        if worker_alive:
            with _flush_cond:
                _flush_req_seq += 1
                target_seq = _flush_req_seq
                _flush_cond.notify_all()

                while _flush_ack_seq < target_seq:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        print(
                            "[llm_inspector] WARNING: flush_worker timed out waiting for worker.",
                            file=sys.stderr,
                        )
                        return
                    _flush_cond.wait(timeout=remaining)
            return

        # Worker was never started (or already stopped) — drain synchronously.
        if _event_queue.empty():
            return

        batch: list[dict] = []
        _drain_queue_nowait(batch, deadline=deadline)
        if not batch:
            return

        conn = get_connection()
        try:
            _flush(conn, batch)
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as exc:  # noqa: BLE001
        print(
            f"[llm_inspector] WARNING: flush_worker failed: {exc}",
            file=sys.stderr,
        )


def get_stats() -> dict[str, int]:
    """Return a thread-safe snapshot of queue counters: queued, dropped, written."""
    with _stats_lock:
        return {
            "queued": _queued_count,
            "dropped": _dropped_count,
            "written": _written_count,
        }


def enqueue_event(event: dict) -> None:
    """
    Place *event* on the internal queue non-blockingly for async persistence.

    - Uses ``put_nowait`` so the caller thread never blocks on queue saturation.
    - If the queue is full, increments the dropped counter and logs a
      rate-limited warning to stderr (at most once per 60 seconds).
    - Never raises.
    """
    global _queued_count, _dropped_count, _last_drop_warn  # noqa: PLW0603

    already_redacted = bool(event.pop("_redaction_done", False)) or bool(event.get("redacted"))
    if not already_redacted:
        try:
            from llm_inspector.redaction import redact_event
            event = redact_event(event)
            event.pop("_redaction_done", None)
        except Exception:
            pass

    try:
        _event_queue.put_nowait(event)
        with _stats_lock:
            _queued_count += 1
    except queue.Full:
        should_warn = False
        dropped_total = 0
        now_mono = time.monotonic()
        with _stats_lock:
            _dropped_count += 1
            dropped_total = _dropped_count
            if _last_drop_warn is None or (now_mono - _last_drop_warn) >= _DROP_WARN_INTERVAL_S:
                _last_drop_warn = now_mono
                should_warn = True
        if should_warn:
            print(
                f"[llm_inspector] WARNING: event queue is full — dropping event(s) (total dropped: {dropped_total}).",
                file=sys.stderr,
            )
