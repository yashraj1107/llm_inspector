"""
cohere_patch.py — Monkey-patch cohere.ClientV2.chat and cohere.AsyncClientV2.chat
so every chat completion call is captured into the llm_inspector pipeline.
"""

import json
import time
import uuid

from llm_inspector.queue_worker import enqueue_event
from llm_inspector.patches.registry import register_patcher

_patched: bool = False
_real_chat = None
_real_async_chat = None

def patch_cohere() -> None:
    """
    Replace ``cohere.ClientV2.chat`` and ``cohere.AsyncClientV2.chat`` with wrappers
    that record every successful call into the llm_inspector pipeline.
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

    import functools

    @functools.wraps(_real_chat)
    def _wrapped_chat(self, *args, **kwargs):
        try:
            from llm_inspector.spans import get_current_span_id, get_current_root_id
            parent_trace_id = get_current_span_id()
            root_trace_id = get_current_root_id()
        except Exception:
            parent_trace_id = None
            root_trace_id = None

        start_time = time.time()
        response = _real_chat(self, *args, **kwargs)

        try:
            try:
                model = kwargs.get("model", "unknown") or "unknown"
            except Exception:
                model = "unknown"

            try:
                request_json = json.dumps(kwargs, default=str)
            except Exception:
                request_json = "{}"

            try:
                text = response.message.content[0].text
                response_json = json.dumps({"content": text})
            except Exception:
                response_json = None

            try:
                prompt_tokens = response.usage.tokens.input_tokens
            except Exception:
                prompt_tokens = None

            try:
                completion_tokens = response.usage.tokens.output_tokens
            except Exception:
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
                                    "arguments": getattr(tc_func, "arguments", None)
                                }
                            })
                    if tool_calls_list:
                        tool_calls_data = json.dumps(tool_calls_list, default=str)
            except Exception:
                tool_calls_data = None

            latency_ms = int((time.time() - start_time) * 1000)

            status = "ok"
            from llm_inspector.config import should_capture
            if not should_capture(status=status):
                return response

            event = {
                "id":                str(uuid.uuid4()),
                "timestamp":         int(time.time()),
                "provider":          "cohere",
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
                "tool_calls":        tool_calls_data,
            }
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
            except Exception:
                event["prompt_id"] = None
                event["prompt_version"] = None
            enqueue_event(event)
        except Exception:
            pass

        return response

    import functools

    @functools.wraps(_real_async_chat)
    async def _wrapped_async_chat(self, *args, **kwargs):
        try:
            from llm_inspector.spans import get_current_span_id, get_current_root_id
            parent_trace_id = get_current_span_id()
            root_trace_id = get_current_root_id()
        except Exception:
            parent_trace_id = None
            root_trace_id = None

        start_time = time.time()
        response = await _real_async_chat(self, *args, **kwargs)

        try:
            try:
                model = kwargs.get("model", "unknown") or "unknown"
            except Exception:
                model = "unknown"

            try:
                request_json = json.dumps(kwargs, default=str)
            except Exception:
                request_json = "{}"

            try:
                text = response.message.content[0].text
                response_json = json.dumps({"content": text})
            except Exception:
                response_json = None

            try:
                prompt_tokens = response.usage.tokens.input_tokens
            except Exception:
                prompt_tokens = None

            try:
                completion_tokens = response.usage.tokens.output_tokens
            except Exception:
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
                                    "arguments": getattr(tc_func, "arguments", None)
                                }
                            })
                    if tool_calls_list:
                        tool_calls_data = json.dumps(tool_calls_list, default=str)
            except Exception:
                tool_calls_data = None

            latency_ms = int((time.time() - start_time) * 1000)

            status = "ok"
            from llm_inspector.config import should_capture
            if not should_capture(status=status):
                return response

            event = {
                "id":                str(uuid.uuid4()),
                "timestamp":         int(time.time()),
                "provider":          "cohere",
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
                "tool_calls":        tool_calls_data,
            }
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
            except Exception:
                event["prompt_id"] = None
                event["prompt_version"] = None
            enqueue_event(event)
        except Exception:
            pass

        return response

    _cohere_mod.ClientV2.chat = _wrapped_chat
    _cohere_mod.AsyncClientV2.chat = _wrapped_async_chat
    _patched = True

register_patcher("cohere", patch_cohere)
