"""
gemini_patch.py — Monkey-patch google.genai.models.Models.generate_content
so every synchronous generate_content call (both successes and errors) is
captured into the llm_inspector pipeline.

SDK: google-genai (the newer SDK, package google.genai).
Class/method patched: google.genai.models.Models.generate_content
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
_real_generate = None

# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def patch_gemini() -> None:
    """
    Replace ``google.genai.models.Models.generate_content`` with a wrapper
    that records every call (both successes and errors) into the llm_inspector
    pipeline.

    Safe to call multiple times — subsequent calls are no-ops.
    Does nothing if google.genai is not installed.
    """
    global _patched, _real_generate  # noqa: PLW0603

    if _patched:
        return

    try:
        import google.genai.models as _models_mod
    except ImportError:
        return  # google-genai not installed — nothing to patch

    _real_generate = _models_mod.Models.generate_content

    @functools.wraps(_real_generate)
    def _wrapped_generate_content(self, *args, **kwargs):  # noqa: ANN001, ANN202
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = _real_generate(self, *args, **kwargs)
        except Exception as exc:
            record_error_event(
                provider="gemini",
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
            try:
                response_json: str | None = json.dumps(
                    {"text": response.text}, default=str
                )
            except Exception:  # noqa: BLE001
                response_json = None

            try:
                prompt_tokens: int | None = (
                    response.usage_metadata.prompt_token_count
                )
            except Exception:  # noqa: BLE001
                prompt_tokens = None

            try:
                completion_tokens: int | None = (
                    response.usage_metadata.candidates_token_count
                )
            except Exception:  # noqa: BLE001
                completion_tokens = None

            try:
                parts = response.candidates[0].content.parts
                fc_parts = [
                    p for p in parts
                    if hasattr(p, "function_call") and p.function_call
                ]
                tool_calls_data = None
                if fc_parts:
                    tool_calls_data = json.dumps(
                        [
                            {
                                "name": p.function_call.name,
                                "args": dict(p.function_call.args),
                            }
                            for p in fc_parts
                        ],
                        default=str,
                    )
            except Exception:  # noqa: BLE001
                tool_calls_data = None

            record_ok_event(
                provider="gemini",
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

    _models_mod.Models.generate_content = _wrapped_generate_content
    _patched = True


# ---------------------------------------------------------------------------
# Register with the central registry (runs at import time)
# ---------------------------------------------------------------------------

register_patcher("gemini", patch_gemini)
