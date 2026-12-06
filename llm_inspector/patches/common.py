"""
common.py — Shared capture, error-recording, redaction, and span/prompt helpers
used across all provider SDK patches.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any


def get_span_context() -> tuple[str | None, str | None]:
    """Return ``(parent_trace_id, root_trace_id)`` from the active span stack."""
    try:
        from llm_inspector.spans import get_current_root_id, get_current_span_id

        return get_current_span_id(), get_current_root_id()
    except Exception:  # noqa: BLE001
        return None, None


def extract_model(kwargs: dict, key: str = "model") -> str:
    """Safely extract the model name from *kwargs*."""
    try:
        return kwargs.get(key, "unknown") or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def serialize_request(payload: Any) -> str:
    """Safely JSON-serialize *payload*, returning ``'{}'`` on failure."""
    try:
        return json.dumps(payload, default=str)
    except Exception:  # noqa: BLE001
        return "{}"


def attach_active_prompt(event: dict) -> None:
    """Attach one-shot prompt tracking metadata to *event* if active."""
    try:
        from llm_inspector.prompts import _active_prompt

        active = _active_prompt.get()
        if active is not None:
            event["prompt_id"] = active["prompt_id"]
            event["prompt_version"] = active["version"]
            _active_prompt.set(None)
        else:
            event["prompt_id"] = None
            event["prompt_version"] = None
    except Exception:  # noqa: BLE001
        event["prompt_id"] = None
        event["prompt_version"] = None


def record_ok_event(
    *,
    provider: str,
    model: str,
    request_json: str,
    response_json: str | None,
    start_time: float,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    parent_trace_id: str | None = None,
    root_trace_id: str | None = None,
    span_type: str | None = "llm_call",
    tool_calls: str | None = None,
    ttft_ms: int | None = None,
    timestamp: int | None = None,
) -> None:
    """Respect sampling config, attach prompt info, and enqueue a successful trace."""
    try:
        from llm_inspector.config import should_capture

        if not should_capture(status="ok"):
            return

        latency_ms = max(0, int((time.time() - start_time) * 1000))
        event: dict[str, Any] = {
            "id":                str(uuid.uuid4()),
            "timestamp":         timestamp if timestamp is not None else int(time.time()),
            "provider":          provider,
            "model":             model,
            "request_json":      request_json,
            "response_json":     response_json,
            "latency_ms":        latency_ms,
            "prompt_tokens":     prompt_tokens,
            "completion_tokens": completion_tokens,
            "status":            "ok",
            "error_message":     None,
            "parent_trace_id":   parent_trace_id,
            "root_trace_id":     root_trace_id,
            "span_type":         span_type,
        }
        if tool_calls is not None:
            event["tool_calls"] = tool_calls
        if ttft_ms is not None:
            event["ttft_ms"] = ttft_ms

        attach_active_prompt(event)
        try:
            from llm_inspector.redaction import redact_event
            event = redact_event(event)
        except Exception:  # noqa: BLE001
            pass

        from llm_inspector.queue_worker import enqueue_event

        enqueue_event(event)
    except Exception:  # noqa: BLE001
        # Capture must NEVER raise into the caller.
        pass


def record_error_event(
    *,
    provider: str,
    model: str,
    request_json: str,
    exc: BaseException,
    start_time: float,
    parent_trace_id: str | None = None,
    root_trace_id: str | None = None,
    span_type: str | None = "llm_call",
    ttft_ms: int | None = None,
    timestamp: int | None = None,
) -> None:
    """
    Build, redact, and enqueue an error trace for a failed SDK call.

    Respects ``error_sample_rate`` via ``should_capture(status="error")``.
    Runs ``error_message`` through ``redact_text`` before enqueueing.
    Completely fail-open — never raises into user code.
    """
    try:
        from llm_inspector.config import should_capture

        if not should_capture(status="error"):
            return

        latency_ms = max(0, int((time.time() - start_time) * 1000))
        raw_error_message = str(exc)
        failure_type = type(exc).__name__

        redacted_flag = 0
        error_message = raw_error_message
        try:
            from llm_inspector.redaction import redact_text

            redacted_msg, was_redacted = redact_text(raw_error_message)
            if was_redacted:
                error_message = redacted_msg
                redacted_flag = 1
        except Exception:  # noqa: BLE001
            error_message = raw_error_message

        event: dict[str, Any] = {
            "id":                str(uuid.uuid4()),
            "timestamp":         timestamp if timestamp is not None else int(time.time()),
            "provider":          provider,
            "model":             model,
            "request_json":      request_json,
            "response_json":     None,
            "latency_ms":        latency_ms,
            "prompt_tokens":     None,
            "completion_tokens": None,
            "status":            "error",
            "error_message":     error_message,
            "failure_type":      failure_type,
            "parent_trace_id":   parent_trace_id,
            "root_trace_id":     root_trace_id,
            "span_type":         span_type,
            "redacted":          redacted_flag,
        }
        if ttft_ms is not None:
            event["ttft_ms"] = ttft_ms

        attach_active_prompt(event)
        try:
            from llm_inspector.redaction import redact_event
            event = redact_event(event)
        except Exception:  # noqa: BLE001
            pass

        from llm_inspector.queue_worker import enqueue_event

        enqueue_event(event)
    except Exception:  # noqa: BLE001
        # Capture must NEVER raise into the caller.
        pass
