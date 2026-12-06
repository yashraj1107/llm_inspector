"""
openai_patch.py — Monkey-patch openai.resources.chat.completions.Completions.create
and AsyncCompletions.create so every chat completion (sync, async, and streaming)
is captured into the llm_inspector pipeline.

Design constraints (all enforced here):
- The original exception propagates to the caller UNCHANGED on API failure.
- Capture logic is wrapped in a bare try/except so it can NEVER raise into
  the caller, even if every field extraction somehow fails.
- patch_openai() is idempotent — safe to call multiple times.
- openai is imported lazily; if it's not installed the function returns silently.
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


def _detect_provider(client) -> str:
    """
    Inspect the client's base_url to determine which real provider this
    call is actually going to. Falls back to 'openai' if base_url is
    unset or points at OpenAI's own domain.
    """
    try:
        client_obj = getattr(client, "_client", client)
        base = str(getattr(client_obj, "base_url", "") or "").lower()
    except Exception:
        return "openai"

    if "deepseek.com" in base:
        return "deepseek"
    if "openai.com" in base or base == "":
        return "openai"
    if "groq.com" in base:
        return "groq"
    if "mistral.ai" in base:
        return "mistral"
    if "perplexity.ai" in base:
        return "perplexity"
    if "together.ai" in base or "togetherai" in base or "together.xyz" in base:
        return "together"
    if "openrouter.ai" in base:
        return "openrouter"
    if "fireworks.ai" in base:
        return "fireworks"
    if "localhost" in base or "127.0.0.1" in base:
        return "ollama"
    if "azure" in base or "openai.azure.com" in base:
        return "azure_openai"
    return "openai-compatible"


def _extract_response_fields(response) -> tuple[str | None, int | None, int | None, str | None]:
    """Extract (response_json, prompt_tokens, completion_tokens, tool_calls_data)."""
    try:
        choice = response.choices[0]
        msg = choice.message
        resp_dict: dict = {"content": msg.content}
        if getattr(msg, "tool_calls", None):
            resp_dict["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": tc.type,
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in msg.tool_calls
            ]
        response_json: str | None = json.dumps(resp_dict, default=str)
    except Exception:  # noqa: BLE001
        response_json = None

    try:
        prompt_tokens: int | None = response.usage.prompt_tokens
    except Exception:  # noqa: BLE001
        prompt_tokens = None

    try:
        completion_tokens: int | None = response.usage.completion_tokens
    except Exception:  # noqa: BLE001
        completion_tokens = None

    try:
        choice = response.choices[0]
        msg = choice.message
        tool_calls_data = None
        if getattr(msg, "tool_calls", None):
            tool_calls_data = json.dumps(
                [
                    {
                        "id": tc.id,
                        "type": tc.type,
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
                default=str,
            )
        elif getattr(msg, "function_call", None):
            tool_calls_data = json.dumps(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": msg.function_call.name,
                            "arguments": msg.function_call.arguments,
                        },
                    }
                ],
                default=str,
            )
    except Exception:  # noqa: BLE001
        tool_calls_data = None

    return response_json, prompt_tokens, completion_tokens, tool_calls_data


def _process_stream_chunk(chunk, accumulated_content: list[str], first_token_time: float | None):
    """Update accumulated content, TTFT, and token usage from one stream chunk."""
    prompt_tokens = None
    completion_tokens = None
    try:
        if first_token_time is None and hasattr(chunk, "choices") and chunk.choices:
            delta = getattr(chunk.choices[0], "delta", None)
            if delta and getattr(delta, "content", None):
                first_token_time = time.time()
    except Exception:  # noqa: BLE001
        pass

    try:
        if hasattr(chunk, "choices") and chunk.choices:
            delta = getattr(chunk.choices[0], "delta", None)
            if delta:
                content = getattr(delta, "content", None)
                if content:
                    accumulated_content.append(content)
        if hasattr(chunk, "usage") and chunk.usage:
            prompt_tokens = getattr(chunk.usage, "prompt_tokens", None)
            completion_tokens = getattr(chunk.usage, "completion_tokens", None)
    except Exception:  # noqa: BLE001
        pass

    return first_token_time, prompt_tokens, completion_tokens


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def patch_openai() -> None:
    """
    Replace ``openai.resources.chat.completions.Completions.create`` and
    ``AsyncCompletions.create`` with wrappers that record every call
    (both successes and errors) into the llm_inspector pipeline.

    Safe to call multiple times — subsequent calls are no-ops.
    Does nothing if the ``openai`` package is not installed.
    """
    global _patched, _real_create, _real_async_create  # noqa: PLW0603

    if _patched:
        return

    try:
        import openai.resources.chat.completions as _completions_mod
    except ImportError:
        return  # openai not installed — nothing to patch

    _real_create = _completions_mod.Completions.create

    @functools.wraps(_real_create)
    def _wrapped_create(self, *args, **kwargs):  # noqa: ANN001, ANN202
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = _real_create(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider=_detect_provider(self),
                model=extract_model(kwargs),
                request_json=serialize_request(kwargs),
                exc=exc,
                start_time=start_time,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
            )
            raise

        is_stream = kwargs.get("stream") is True
        if is_stream:
            def _stream_generator(original_generator, start_t, client_ref):
                accumulated_content: list[str] = []
                prompt_tokens, completion_tokens = None, None
                _first_token_time = None
                model = extract_model(kwargs)
                request_json = serialize_request(kwargs)

                try:
                    for chunk in original_generator:
                        yield chunk
                        _first_token_time, pt, ct = _process_stream_chunk(
                            chunk, accumulated_content, _first_token_time
                        )
                        if pt is not None:
                            prompt_tokens = pt
                        if ct is not None:
                            completion_tokens = ct
                except Exception as exc:
                    ttft_ms = (
                        int((_first_token_time - start_t) * 1000)
                        if _first_token_time is not None
                        else None
                    )
                    record_error_event(
                        provider=_detect_provider(client_ref),
                        model=model,
                        request_json=request_json,
                        exc=exc,
                        start_time=start_t,
                        parent_trace_id=parent_trace_id,
                        root_trace_id=root_trace_id,
                        span_type="llm_call",
                        ttft_ms=ttft_ms,
                    )
                    raise

                try:
                    ttft_ms = (
                        int((_first_token_time - start_t) * 1000)
                        if _first_token_time is not None
                        else None
                    )
                    record_ok_event(
                        provider=_detect_provider(client_ref),
                        model=model,
                        request_json=request_json,
                        response_json=json.dumps(
                            {"content": "".join(accumulated_content)}, default=str
                        ),
                        start_time=start_t,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        parent_trace_id=parent_trace_id,
                        root_trace_id=root_trace_id,
                        span_type="llm_call",
                        ttft_ms=ttft_ms,
                    )
                except Exception:  # noqa: BLE001
                    pass

            return _stream_generator(response, start_time, self)

        try:
            response_json, prompt_tokens, completion_tokens, tool_calls_data = (
                _extract_response_fields(response)
            )
            record_ok_event(
                provider=_detect_provider(self),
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

    _real_async_create = _completions_mod.AsyncCompletions.create

    @functools.wraps(_real_async_create)
    async def _wrapped_async_create(self, *args, **kwargs):
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = await _real_async_create(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider=_detect_provider(self),
                model=extract_model(kwargs),
                request_json=serialize_request(kwargs),
                exc=exc,
                start_time=start_time,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
            )
            raise

        is_stream = kwargs.get("stream") is True
        if is_stream:
            async def _async_stream_generator(original_generator, start_t, client_ref):
                accumulated_content: list[str] = []
                prompt_tokens, completion_tokens = None, None
                _first_token_time = None
                model = extract_model(kwargs)
                request_json = serialize_request(kwargs)

                try:
                    async for chunk in original_generator:
                        yield chunk
                        _first_token_time, pt, ct = _process_stream_chunk(
                            chunk, accumulated_content, _first_token_time
                        )
                        if pt is not None:
                            prompt_tokens = pt
                        if ct is not None:
                            completion_tokens = ct
                except Exception as exc:
                    ttft_ms = (
                        int((_first_token_time - start_t) * 1000)
                        if _first_token_time is not None
                        else None
                    )
                    record_error_event(
                        provider=_detect_provider(client_ref),
                        model=model,
                        request_json=request_json,
                        exc=exc,
                        start_time=start_t,
                        parent_trace_id=parent_trace_id,
                        root_trace_id=root_trace_id,
                        span_type="llm_call",
                        ttft_ms=ttft_ms,
                    )
                    raise

                try:
                    ttft_ms = (
                        int((_first_token_time - start_t) * 1000)
                        if _first_token_time is not None
                        else None
                    )
                    record_ok_event(
                        provider=_detect_provider(client_ref),
                        model=model,
                        request_json=request_json,
                        response_json=json.dumps(
                            {"content": "".join(accumulated_content)}, default=str
                        ),
                        start_time=start_t,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        parent_trace_id=parent_trace_id,
                        root_trace_id=root_trace_id,
                        span_type="llm_call",
                        ttft_ms=ttft_ms,
                    )
                except Exception:  # noqa: BLE001
                    pass

            return _async_stream_generator(response, start_time, self)

        try:
            response_json, prompt_tokens, completion_tokens, tool_calls_data = (
                _extract_response_fields(response)
            )
            record_ok_event(
                provider=_detect_provider(self),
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

    _completions_mod.Completions.create = _wrapped_create
    _completions_mod.AsyncCompletions.create = _wrapped_async_create
    _patched = True


# ---------------------------------------------------------------------------
# Register with the central registry (runs at import time)
# ---------------------------------------------------------------------------

register_patcher("openai", patch_openai)
