"""
bedrock_patch.py — Wrap a boto3 bedrock-runtime client to capture converse() calls.
Unlike other providers, Bedrock requires explicit wrapping because boto3 clients
are dynamically generated and cannot be patched reliably at the class level.
"""

import functools
import json
import time
import uuid

def wrap_bedrock(client):
    """
    Wrap a boto3 bedrock-runtime client to capture converse() calls.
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
        
        try:
            from llm_inspector.spans import get_current_span_id, get_current_root_id
            parent_trace_id = get_current_span_id()
            root_trace_id = get_current_root_id()
        except Exception:
            parent_trace_id = None
            root_trace_id = None
        
        response = original_converse(**kwargs)
        
        try:
            model = kwargs.get("modelId", "unknown")
            
            request_data = {
                "modelId": model,
                "messages": kwargs.get("messages", []),
                "system":   kwargs.get("system", []),
            }
            request_json = json.dumps(request_data, default=str)
            
            try:
                content_blocks = (response.get("output", {})
                                          .get("message", {})
                                          .get("content", []))
                text_content = " ".join(
                    block.get("text", "") 
                    for block in content_blocks 
                    if block.get("text") is not None
                )
                response_json = json.dumps(
                    {"content": text_content}, default=str)
            except Exception:
                response_json = None
            
            try:
                usage = response.get("usage", {})
                prompt_tokens = usage.get("inputTokens")
                completion_tokens = usage.get("outputTokens")
            except Exception:
                prompt_tokens = None
                completion_tokens = None
            
            status = "ok"
            from llm_inspector.config import should_capture
            if not should_capture(status=status):
                return response

            event = {
                "id":                 str(uuid.uuid4()),
                "timestamp":          int(start_time),
                "provider":           "bedrock",
                "model":              model,
                "request_json":       request_json,
                "response_json":      response_json,
                "latency_ms":         int((time.time() - start_time) * 1000),
                "prompt_tokens":      prompt_tokens,
                "completion_tokens":  completion_tokens,
                "status":             "ok",
                "error_message":      None,
                "span_type":          "llm_call",
                "parent_trace_id":    parent_trace_id,
                "root_trace_id":      root_trace_id,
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
            from llm_inspector.queue_worker import enqueue_event
            enqueue_event(event)
        except Exception:
            pass
        
        return response

    wrapped_converse._llm_inspector_wrapped = True
    client.converse = wrapped_converse
    return client
