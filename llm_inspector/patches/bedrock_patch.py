"""
bedrock_patch.py — Wrap a boto3 bedrock-runtime client to capture converse() calls.
Unlike other providers, Bedrock requires explicit wrapping because boto3 clients
are dynamically generated and cannot be patched reliably at the class level.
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


def _bedrock_request_json(kwargs: dict, model: str) -> str:
    request_data = {
        "modelId": model,
        "messages": kwargs.get("messages", []),
        "system":   kwargs.get("system", []),
    }
    return serialize_request(request_data)


def wrap_bedrock(client):
    """
    Wrap a boto3 bedrock-runtime client to capture converse() calls
    (both successes and errors).
    Usage:
        bedrock = boto3.client('bedrock-runtime', region_name='us-east-1')
        bedrock = llm_inspector.wrap_bedrock(bedrock)
    """
    original_converse = getattr(client, "converse", None)
    if not original_converse:
        return client

    # Avoid wrapping multiple times
    if getattr(original_converse, "_llm_inspector_wrapped", False) is True:
        return client

    @functools.wraps(original_converse)
    def wrapped_converse(**kwargs):
        start_time = time.time()
        parent_trace_id, root_trace_id = get_span_context()

        try:
            response = original_converse(**kwargs)
        except Exception as exc:
            model = extract_model(kwargs, key="modelId")
            record_error_event(
                provider="bedrock",
                model=model,
                request_json=_bedrock_request_json(kwargs, model),
                exc=exc,
                start_time=start_time,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
                timestamp=int(start_time),
            )
            raise

        try:
            model = extract_model(kwargs, key="modelId")
            request_json = _bedrock_request_json(kwargs, model)

            try:
                content_blocks = (
                    response.get("output", {})
                    .get("message", {})
                    .get("content", [])
                )
                text_content = " ".join(
                    block.get("text", "")
                    for block in content_blocks
                    if block.get("text") is not None
                )
                response_json = json.dumps({"content": text_content}, default=str)
            except Exception:  # noqa: BLE001
                response_json = None

            try:
                usage = response.get("usage", {})
                prompt_tokens = usage.get("inputTokens")
                completion_tokens = usage.get("outputTokens")
            except Exception:  # noqa: BLE001
                prompt_tokens = None
                completion_tokens = None

            record_ok_event(
                provider="bedrock",
                model=model,
                request_json=request_json,
                response_json=response_json,
                start_time=start_time,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                parent_trace_id=parent_trace_id,
                root_trace_id=root_trace_id,
                span_type="llm_call",
                timestamp=int(start_time),
            )
        except Exception:  # noqa: BLE001
            pass

        return response

    wrapped_converse._llm_inspector_wrapped = True
    client.converse = wrapped_converse
    return client
