"""Tests pinning the exact streaming & secondary entry-point support matrix."""

import json
import sqlite3

import pytest

import llm_inspector


def _fetch_llm_rows() -> list[dict]:
    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM traces WHERE span_type = 'llm_call' ORDER BY rowid ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _httpx_for_sdk(sdk_mod):
    cls = getattr(sdk_mod, "DefaultHttpxClient", None)
    if cls is not None:
        for base in cls.__mro__:
            if base.__module__.startswith("httpx2"):
                import httpx2

                return httpx2
    import httpx

    return httpx


@pytest.mark.xfail(
    strict=True,
    reason="anthropic_patch wraps Messages.create synchronously without iterating SSE streams; streamed text & tokens are not captured.",
)
def test_anthropic_create_stream_true_unsupported(auto_inspector):
    anthropic = pytest.importorskip("anthropic")
    hx = _httpx_for_sdk(anthropic)

    sse = (
        "event: message_start\n"
        'data: {"type":"message_start","message":{"id":"msg_s1","type":"message","role":"assistant","content":[],"model":"claude-3-5-sonnet-20241022","usage":{"input_tokens":5,"output_tokens":0}}}\n\n'
        "event: content_block_start\n"
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
        "event: content_block_delta\n"
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Streamed Claude"}}\n\n'
        "event: message_delta\n"
        'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}}\n\n'
        "event: message_stop\n"
        'data: {"type":"message_stop"}\n\n'
    ).encode("utf-8")

    client = anthropic.Anthropic(
        api_key="sk-ant-fake",
        max_retries=0,
        http_client=hx.Client(
            transport=hx.MockTransport(
                lambda req: hx.Response(
                    200, headers={"content-type": "text/event-stream"}, content=sse
                )
            )
        ),
    )

    stream = client.messages.create(
        model="claude-3-5-sonnet-20241022",
        max_tokens=32,
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    for _ in stream:
        pass

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1
    assert rows[0]["response_json"] is not None
    assert "Streamed Claude" in rows[0]["response_json"]


@pytest.mark.xfail(
    strict=True,
    reason="anthropic_patch does not wrap Messages.stream() / MessageStreamManager; streamed response text & usage are not captured.",
)
def test_anthropic_messages_stream_context_manager_unsupported(auto_inspector):
    anthropic = pytest.importorskip("anthropic")
    hx = _httpx_for_sdk(anthropic)

    sse = (
        "event: message_start\n"
        'data: {"type":"message_start","message":{"id":"msg_s2","type":"message","role":"assistant","content":[],"model":"claude-3-5-sonnet-20241022","usage":{"input_tokens":5,"output_tokens":0}}}\n\n'
        "event: content_block_start\n"
        'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n'
        "event: content_block_delta\n"
        'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"CM Stream"}}\n\n'
        "event: message_stop\n"
        'data: {"type":"message_stop"}\n\n'
    ).encode("utf-8")

    client = anthropic.Anthropic(
        api_key="sk-ant-fake",
        max_retries=0,
        http_client=hx.Client(
            transport=hx.MockTransport(
                lambda req: hx.Response(
                    200, headers={"content-type": "text/event-stream"}, content=sse
                )
            )
        ),
    )

    with client.messages.stream(
        model="claude-3-5-sonnet-20241022",
        max_tokens=32,
        messages=[{"role": "user", "content": "hi"}],
    ) as stream:
        text = "".join(stream.text_stream)
    assert text == "CM Stream"

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1
    assert rows[0]["response_json"] is not None
    assert "CM Stream" in rows[0]["response_json"]


@pytest.mark.xfail(
    strict=True,
    reason="gemini_patch does not patch google.genai.models.Models.generate_content_stream.",
)
def test_gemini_generate_content_stream_unsupported(auto_inspector):
    genai = pytest.importorskip("google.genai")
    from google.genai import types
    import httpx

    sse = (
        'data: {"candidates":[{"content":{"role":"model","parts":[{"text":"Gemini stream"}]},"finishReason":"STOP"}],'
        '"usageMetadata":{"promptTokenCount":4,"candidatesTokenCount":3}}\n\n'
    ).encode("utf-8")

    client = genai.Client(
        api_key="AIzaSyFakeClientKey",
        http_options=types.HttpOptions(
            httpx_client=httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200, headers={"content-type": "text/event-stream"}, content=sse
                    )
                )
            )
        ),
    )

    chunks = list(
        client.models.generate_content_stream(model="gemini-2.5-flash", contents="stream hi")
    )
    assert chunks

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1


@pytest.mark.xfail(
    strict=True,
    reason="gemini_patch only patches sync Models.generate_content; AsyncModels (client.aio) is unpatched.",
)
async def test_gemini_async_unsupported(auto_inspector):
    genai = pytest.importorskip("google.genai")
    from google.genai import types
    import httpx

    client = genai.Client(
        api_key="AIzaSyFakeClientKey",
        http_options=types.HttpOptions(
            httpx_async_client=httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200,
                        json={
                            "candidates": [
                                {
                                    "content": {"role": "model", "parts": [{"text": "async gem"}]},
                                    "finishReason": "STOP",
                                }
                            ],
                            "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2},
                        },
                    )
                )
            )
        ),
    )

    resp = await client.aio.models.generate_content(model="gemini-2.5-flash", contents="hi")
    assert "async gem" in resp.text

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1


@pytest.mark.xfail(
    strict=True,
    reason="cohere_patch does not patch ClientV2.chat_stream / AsyncClientV2.chat_stream.",
)
def test_cohere_chat_stream_unsupported(auto_inspector):
    cohere = pytest.importorskip("cohere")
    import httpx

    sse = (
        "event: message-start\n"
        'data: {"type":"message-start","id":"coh-s1","delta":{"message":{"role":"assistant","content":[],"tool_plan":"","tool_calls":[]}}}\n\n'
        "event: content-delta\n"
        'data: {"type":"content-delta","index":0,"delta":{"message":{"content":{"text":"Cohere stream"}}}}\n\n'
        "event: message-end\n"
        'data: {"type":"message-end","delta":{"finish_reason":"COMPLETE","usage":{"tokens":{"input_tokens":3,"output_tokens":2}}}}\n\n'
    ).encode("utf-8")

    client = cohere.ClientV2(
        api_key="fake-cohere",
        max_retries=0,
        httpx_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(
                    200, headers={"content-type": "text/event-stream"}, content=sse
                )
            )
        ),
    )

    events = list(
        client.chat_stream(
            model="command-r-plus",
            messages=[{"role": "user", "content": "hi"}],
        )
    )
    assert events

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1


@pytest.mark.xfail(
    strict=True,
    reason="wrap_bedrock only wraps client.converse; converse_stream is unpatched.",
)
def test_bedrock_converse_stream_unsupported(auto_inspector):
    boto3 = pytest.importorskip("boto3")
    from botocore.stub import Stubber

    raw_client = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        aws_access_key_id="AKIAFAKE000000000000",
        aws_secret_access_key="fake-secret",
    )
    stubber = Stubber(raw_client)
    stubber.add_response("converse_stream", {"stream": []})

    wrapped = llm_inspector.wrap_bedrock(raw_client)
    with stubber:
        wrapped.converse_stream(
            modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
            messages=[{"role": "user", "content": [{"text": "hi"}]}],
        )

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1


@pytest.mark.xfail(
    strict=True,
    reason="wrap_bedrock only wraps client.converse; invoke_model is unpatched.",
)
def test_bedrock_invoke_model_unsupported(auto_inspector):
    boto3 = pytest.importorskip("boto3")
    import io
    from botocore.stub import Stubber

    raw_client = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        aws_access_key_id="AKIAFAKE000000000000",
        aws_secret_access_key="fake-secret",
    )
    stubber = Stubber(raw_client)
    stubber.add_response(
        "invoke_model",
        {
            "body": io.BytesIO(json.dumps({"completion": "ok"}).encode("utf-8")),
            "contentType": "application/json",
        },
    )

    wrapped = llm_inspector.wrap_bedrock(raw_client)
    with stubber:
        wrapped.invoke_model(
            modelId="anthropic.claude-v2",
            body=json.dumps({"prompt": "hi"}).encode("utf-8"),
        )

    llm_inspector.flush(timeout=3.0)
    rows = _fetch_llm_rows()
    assert len(rows) == 1
