"""
cohere_patch.py — Monkey-patch cohere.ClientV2.chat and cohere.AsyncClientV2.chat
so every chat completion call (both successes and errors) is captured into
the llm_inspector pipeline.
"""

import functools
import json
import time
import uuid

from llm_inspector.patches.common import (
    extract_model,
    get_span_context,
    record_error_event,
    record_ok_event,
    serialize_request,
)
from llm_inspector.patches.registry import register_patcher

_patched: bool = False
_real_chat = None
_real_async_chat = None


def _extract_response_fields(response) -> tuple[str | None, int | None, int | None, str | None]:
    """Extract (response_json, prompt_tokens, completion_tokens, tool_calls_data)."""
    try:
        text = response.message.content[0].text
        response_json = json.dumps({"content": text})
    except Exception:  # noqa: BLE001
        response_json = None

    try:
        prompt_tokens = response.usage.tokens.input_tokens
    except Exception:  # noqa: BLE001
        prompt_tokens = None

    try:
        completion_tokens = response.usage.tokens.output_tokens
    except Exception:  # noqa: BLE001
        completion_tokens = None

    try:
        tool_calls_data = None
        if getattr(response.message, "tool_calls", None):
            tool_calls_list = []
            for tc in response.message.tool_calls:
                tc_id = getattr(tc, "id", None) or str(uuid.uuid4())
                tc_type = getattr(tc, "type", "function")
                tc_func = getattr(tc, "function", None)
                if tc_func:
                    tool_calls_list.append({
                        "id": tc_id,
                        "type": tc_type,
                        "function": {
                            "name": getattr(tc_func, "name", None),
                            "arguments": getattr(tc_func, "arguments", None),
                        },
                    })
            if tool_calls_list:
                tool_calls_data = json.dumps(tool_calls_list, default=str)
    except Exception:  # noqa: BLE001
        tool_calls_data = None

    return response_json, prompt_tokens, completion_tokens, tool_calls_data


def patch_cohere() -> None:
    """
    Replace ``cohere.ClientV2.chat`` and ``cohere.AsyncClientV2.chat`` with wrappers
    that record every call (both successes and errors) into the llm_inspector pipeline.
    """
    global _patched, _real_chat, _real_async_chat  # noqa: PLW0603

    if _patched:
        return

    try:
        import cohere as _cohere_mod
    except ImportError:
        return

    _real_chat = _cohere_mod.ClientV2.chat
    _real_async_chat = _cohere_mod.AsyncClientV2.chat

    @functools.wraps(_real_chat)
    def _wrapped_chat(self, *args, **kwargs):
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = _real_chat(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider="cohere",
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
                provider="cohere",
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

    @functools.wraps(_real_async_chat)
    async def _wrapped_async_chat(self, *args, **kwargs):
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = await _real_async_chat(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider="cohere",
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
                provider="cohere",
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

    _cohere_mod.ClientV2.chat = _wrapped_chat
    _cohere_mod.AsyncClientV2.chat = _wrapped_async_chat
    _patched = True


register_patcher("cohere", patch_cohere)
