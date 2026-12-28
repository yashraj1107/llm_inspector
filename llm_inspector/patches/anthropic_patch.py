"""
anthropic_patch.py — Monkey-patch anthropic.resources.messages.Messages.create
and AsyncMessages.create so every message call (both successes and errors) is
captured into the llm_inspector pipeline.

Design constraints:
- Idempotent via module-level _patched bool.
- Lazy import: silently no-ops if anthropic is not installed.
- Real exceptions propagate to the caller completely unchanged.
- All capture logic wrapped in an outer try/except that can never raise.

Anthropic-specific field differences vs OpenAI:
- response.content  → list of content blocks (type "text" or "tool_use")
- usage.input_tokens  → maps to prompt_tokens in the trace
- usage.output_tokens → maps to completion_tokens in the trace
"""

import functools
import json
import time

from llm_inspector.patches.common import (
    extract_model,
    get_span_context,
    record_error_event,
    record_ok_event,
    serialize_request,
)
from llm_inspector.patches.registry import register_patcher

# ---------------------------------------------------------------------------
# Idempotency guard
# ---------------------------------------------------------------------------

_patched: bool = False
_real_create = None
_real_async_create = None

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _extract_response_fields(response) -> tuple[str | None, int | None, int | None, str | None]:
    """Extract (response_json, prompt_tokens, completion_tokens, tool_calls_data)."""
    try:
        content_blocks = []
        for block in response.content:
            btype = getattr(block, "type", None)
            if btype == "text":
                content_blocks.append({
                    "type": "text",
                    "text": getattr(block, "text", None),
                })
            elif btype == "tool_use":
                content_blocks.append({
                    "type":  "tool_use",
                    "id":    getattr(block, "id", None),
                    "name":  getattr(block, "name", None),
                    "input": getattr(block, "input", None),
                })
            else:
                content_blocks.append({"type": btype})
        response_json: str | None = json.dumps({"content": content_blocks}, default=str)
    except Exception:  # noqa: BLE001
        response_json = None

    try:
        prompt_tokens: int | None = response.usage.input_tokens
    except Exception:  # noqa: BLE001
        prompt_tokens = None

    try:
        completion_tokens: int | None = response.usage.output_tokens
    except Exception:  # noqa: BLE001
        completion_tokens = None

    try:
        tool_blocks = [
            block for block in response.content
            if getattr(block, "type", None) == "tool_use"
        ]
        tool_calls_data = None
        if tool_blocks:
            tool_calls_data = json.dumps(
                [
                    {
                        "id":    block.id,
                        "type":  "tool_use",
                        "name":  block.name,
                        "input": block.input,
                    }
                    for block in tool_blocks
                ],
                default=str,
            )
    except Exception:  # noqa: BLE001
        tool_calls_data = None

    return response_json, prompt_tokens, completion_tokens, tool_calls_data


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def patch_anthropic() -> None:
    """
    Replace ``anthropic.resources.messages.Messages.create`` and
    ``AsyncMessages.create`` with wrappers that record every call (both
    successes and errors) into the llm_inspector pipeline.

    Safe to call multiple times — subsequent calls are no-ops.
    Does nothing if the ``anthropic`` package is not installed.
    """
    global _patched, _real_create, _real_async_create  # noqa: PLW0603

    if _patched:
        return

    try:
        import anthropic.resources.messages as _messages_mod
    except ImportError:
        return  # anthropic not installed — nothing to patch

    _real_create = _messages_mod.Messages.create

    @functools.wraps(_real_create)
    def _wrapped_create(self, *args, **kwargs):  # noqa: ANN001, ANN202
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = _real_create(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider="anthropic",
                model=extract_model(kwargs),
                request_json=serialize_request(kwargs),
                exc=exc,
                start_time=start_time,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
            )
            raise

        try:
            response_json, prompt_tokens, completion_tokens, tool_calls_data = (
                _extract_response_fields(response)
            )
            record_ok_event(
                provider="anthropic",
                model=extract_model(kwargs),
                request_json=serialize_request(kwargs),
                response_json=response_json,
                start_time=start_time,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
                tool_calls=tool_calls_data,
            )
        except Exception:  # noqa: BLE001
            pass

        return response

    _real_async_create = _messages_mod.AsyncMessages.create

    @functools.wraps(_real_async_create)
    async def _wrapped_async_create(self, *args, **kwargs):
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = await _real_async_create(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider="anthropic",
                model=extract_model(kwargs),
                request_json=serialize_request(kwargs),
                exc=exc,
                start_time=start_time,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
            )
            raise

        try:
            response_json, prompt_tokens, completion_tokens, tool_calls_data = (
                _extract_response_fields(response)
            )
            record_ok_event(
                provider="anthropic",
                model=extract_model(kwargs),
                request_json=serialize_request(kwargs),
                response_json=response_json,
                start_time=start_time,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
                tool_calls=tool_calls_data,
            )
        except Exception:  # noqa: BLE001
            pass

        return response

    _messages_mod.Messages.create = _wrapped_create
    _messages_mod.AsyncMessages.create = _wrapped_async_create
    _patched = True


# ---------------------------------------------------------------------------
# Register with the central registry (runs at import time)
# ---------------------------------------------------------------------------

register_patcher("anthropic", patch_anthropic)
