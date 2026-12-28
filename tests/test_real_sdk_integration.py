"""Integration tests against REAL installed SDKs with HTTP/botocore-level mocking."""

import json
import sqlite3

import pytest

import llm_inspector


def _fetch_all_traces() -> list[dict]:
    conn = sqlite3.connect(str(llm_inspector.db_path()))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM traces ORDER BY rowid ASC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _httpx_for_sdk(sdk_mod, *, is_async: bool = False):
    """
    Return the httpx-compatible module (httpx or httpx2) used by *sdk_mod*'s
    DefaultHttpxClient / DefaultAsyncHttpxClient so MockTransport passes isinstance checks.
    """
    if is_async:
        cls = getattr(sdk_mod, "DefaultAsyncHttpxClient", None)
    else:
        cls = getattr(sdk_mod, "DefaultHttpxClient", None)
    if cls is not None:
        for base in cls.__mro__:
            if base.__module__.startswith("httpx2"):
                import httpx2

                return httpx2
    import httpx

    return httpx


# ===========================================================================
# 1. OpenAI (real SDK + httpx MockTransport)
# ===========================================================================


def test_openai_real_sdk_sync_tools_spans_and_errors(auto_inspector):
    openai = pytest.importorskip("openai")
    hx = _httpx_for_sdk(openai)
    llm_inspector.configure(redact_api_keys=True)

    call_mode = {"step": "ok_span"}

    def handler(request):
        mode = call_mode["step"]
        if mode == "ok_span":
            return hx.Response(
                200,
                json={
                    "id": "chatcmpl-1",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Paris"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 15, "completion_tokens": 7, "total_tokens": 22},
                },
            )
        if mode == "tools":
            return hx.Response(
                200,
                json={
                    "id": "chatcmpl-2",
                    "object": "chat.completion",
                    "created": 1700000001,
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_weather_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_weather",
                                            "arguments": '{"city": "Paris"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 25, "completion_tokens": 12, "total_tokens": 37},
                },
            )
        if mode == "401":
            return hx.Response(
                401,
                json={
                    "error": {
                        "message": "Incorrect API key: sk-proj-FakeSecretKey1234567890",
                        "type": "invalid_request_error",
                    }
                },
            )
        if mode == "429":
            return hx.Response(
                429,
                json={"error": {"message": "Rate limit exceeded", "type": "rate_limit_error"}},
            )
        if mode == "timeout":
            raise hx.ReadTimeout("timed out", request=request)
        raise AssertionError(f"Unknown mode: {mode}")

    client = openai.OpenAI(
        api_key="sk-fake",
        max_retries=0,
        http_client=hx.Client(transport=hx.MockTransport(handler)),
    )

    # 1. Success inside nested span
    with llm_inspector.span("agent_root") as s:
        span_id = s.span_id
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "Capital of France?"}],
        )
    assert resp.choices[0].message.content == "Paris"

    # 2. Tool call response
    call_mode["step"] = "tools"
    tool_resp = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Weather in Paris?"}],
    )
    assert tool_resp.choices[0].message.tool_calls[0].function.name == "get_weather"

    # 3. Errors: 401 (with redacted key), 429, Timeout
    call_mode["step"] = "401"
    with pytest.raises(openai.AuthenticationError):
        client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "x"}])

    call_mode["step"] = "429"
    with pytest.raises(openai.RateLimitError):
        client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "x"}])

    call_mode["step"] = "timeout"
    with pytest.raises(openai.APITimeoutError):
        client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": "x"}])

    llm_inspector.flush(timeout=3.0)

    rows = _fetch_all_traces()
    llm_rows = [r for r in rows if r["span_type"] == "llm_call"]
    assert len(llm_rows) == 5

    ok_span_row = llm_rows[0]
    assert ok_span_row["provider"] == "openai"
    assert ok_span_row["model"] == "gpt-4o-mini"
    assert ok_span_row["prompt_tokens"] == 15
    assert ok_span_row["completion_tokens"] == 7
    assert ok_span_row["status"] == "ok"
    assert ok_span_row["parent_trace_id"] == span_id
    assert ok_span_row["root_trace_id"] == span_id

    tool_row = llm_rows[1]
    assert tool_row["status"] == "ok"
    parsed_tools = json.loads(tool_row["tool_calls"])
    assert parsed_tools[0]["function"]["name"] == "get_weather"

    err_401 = llm_rows[2]
    assert err_401["status"] == "error"
    assert err_401["failure_type"] == "AuthenticationError"
    assert "sk-proj-FakeSecretKey1234567890" not in err_401["error_message"]
    assert "[REDACTED]" in err_401["error_message"]

    err_429 = llm_rows[3]
    assert err_429["status"] == "error"
    assert err_429["failure_type"] == "RateLimitError"

    err_timeout = llm_rows[4]
    assert err_timeout["status"] == "error"
    assert err_timeout["failure_type"] == "APITimeoutError"


async def test_openai_real_sdk_async_and_streaming(auto_inspector):
    openai = pytest.importorskip("openai")
    hx_sync = _httpx_for_sdk(openai, is_async=False)
    hx_async = _httpx_for_sdk(openai, is_async=True)

    sse_ok = (
        'data: {"id":"cmpl-s1","object":"chat.completion.chunk","created":1700000000,'
        '"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"role":"assistant","content":"Hello "},"finish_reason":null}]}\n\n'
        'data: {"id":"cmpl-s1","object":"chat.completion.chunk","created":1700000000,'
        '"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"world!"},"finish_reason":"stop"}],'
        '"usage":{"prompt_tokens":9,"completion_tokens":4,"total_tokens":13}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")

    # Sync stream success + sync stream mid-stream failure
    class SyncFailingStream(hx_sync.SyncByteStream):
        def __iter__(self):
            yield (
                b'data: {"id":"cmpl-s2","object":"chat.completion.chunk","created":1700000000,'
                b'"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"Part1"},"finish_reason":null}]}\n\n'
            )
            raise hx_sync.ReadError("network drop mid-stream")

    sync_mode = {"fail": False}

    def sync_handler(request):
        if sync_mode["fail"]:
            return hx_sync.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=SyncFailingStream(),
            )
        return hx_sync.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse_ok,
        )

    sync_client = openai.OpenAI(
        api_key="sk-fake",
        max_retries=0,
        http_client=hx_sync.Client(transport=hx_sync.MockTransport(sync_handler)),
    )

    # 1. Sync stream success
    stream_ok = sync_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Say hello"}],
        stream=True,
        stream_options={"include_usage": True},
    )
    chunks_ok = [c.choices[0].delta.content for c in stream_ok if c.choices and c.choices[0].delta.content]
    assert "".join(chunks_ok) == "Hello world!"

    # 2. Sync mid-stream failure
    sync_mode["fail"] = True
    stream_fail = sync_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Fail mid stream"}],
        stream=True,
    )
    received = []
    with pytest.raises(Exception):
        for c in stream_fail:
            if c.choices and c.choices[0].delta.content:
                received.append(c.choices[0].delta.content)
    assert received == ["Part1"]

    # Async non-stream + async stream + async 429
    async_mode = {"kind": "ok"}

    class AsyncFailingStream(hx_async.AsyncByteStream):
        async def __aiter__(self):
            yield (
                b'data: {"id":"cmpl-as2","object":"chat.completion.chunk","created":1700000000,'
                b'"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"Async1"},"finish_reason":null}]}\n\n'
            )
            raise hx_async.ReadError("async stream dropped")

    async def async_handler(request):
        k = async_mode["kind"]
        if k == "ok":
            return hx_async.Response(
                200,
                json={
                    "id": "chatcmpl-a1",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Async ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
                },
            )
        if k == "stream_ok":
            return hx_async.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse_ok,
            )
        if k == "stream_fail":
            return hx_async.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=AsyncFailingStream(),
            )
        return hx_async.Response(429, json={"error": {"message": "Async limit"}})

    async_client = openai.AsyncOpenAI(
        api_key="sk-fake",
        max_retries=0,
        http_client=hx_async.AsyncClient(transport=hx_async.MockTransport(async_handler)),
    )

    with llm_inspector.span("async_openai_span") as s:
        async_span_id = s.span_id
        aresp = await async_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "Async hi"}],
        )
    assert aresp.choices[0].message.content == "Async ok"

    async_mode["kind"] = "stream_ok"
    astream = await async_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Async stream"}],
        stream=True,
    )
    achunks = [c.choices[0].delta.content async for c in astream if c.choices and c.choices[0].delta.content]
    assert "".join(achunks) == "Hello world!"

    async_mode["kind"] = "stream_fail"
    afail = await async_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Async stream fail"}],
        stream=True,
    )
    with pytest.raises(Exception):
        async for _ in afail:
            pass

    llm_inspector.flush(timeout=3.0)

    llm_rows = [r for r in _fetch_all_traces() if r["span_type"] == "llm_call"]
    assert len(llm_rows) == 5

    # Sync stream ok
    assert llm_rows[0]["status"] == "ok"
    assert json.loads(llm_rows[0]["response_json"])["content"] == "Hello world!"
    assert llm_rows[0]["prompt_tokens"] == 9
    assert llm_rows[0]["completion_tokens"] == 4

    # Sync mid-stream error
    assert llm_rows[1]["status"] == "error"
    assert llm_rows[1]["ttft_ms"] is not None

    # Async nested span ok
    assert llm_rows[2]["status"] == "ok"
    assert llm_rows[2]["parent_trace_id"] == async_span_id
    assert llm_rows[2]["root_trace_id"] == async_span_id
    assert llm_rows[2]["prompt_tokens"] == 11
    assert llm_rows[2]["completion_tokens"] == 5

    # Async stream ok
    assert llm_rows[3]["status"] == "ok"
    assert json.loads(llm_rows[3]["response_json"])["content"] == "Hello world!"

    # Async mid-stream error
    assert llm_rows[4]["status"] == "error"
    assert llm_rows[4]["ttft_ms"] is not None


# ===========================================================================
# 2. Anthropic (real SDK + httpx MockTransport)
# ===========================================================================


async def test_anthropic_real_sdk_sync_async_tools_spans_errors(auto_inspector):
    anthropic = pytest.importorskip("anthropic")
    hx_sync = _httpx_for_sdk(anthropic, is_async=False)
    hx_async = _httpx_for_sdk(anthropic, is_async=True)
    llm_inspector.configure(redact_api_keys=True)

    mode = {"step": "ok"}

    def sync_handler(request):
        step = mode["step"]
        if step == "ok":
            return hx_sync.Response(
                200,
                json={
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-3-5-sonnet-20241022",
                    "content": [
                        {"type": "text", "text": "Checking weather"},
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "lookup_weather",
                            "input": {"city": "Tokyo"},
                        },
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 18, "output_tokens": 9},
                },
            )
        if step == "401":
            return hx_sync.Response(
                401,
                json={
                    "type": "error",
                    "error": {
                        "type": "authentication_error",
                        "message": "Invalid x-api-key: sk-ant-api03-FakeAnthropicSecret123456",
                    },
                },
            )
        if step == "429":
            return hx_sync.Response(
                429,
                json={"type": "error", "error": {"type": "rate_limit_error", "message": "Too many requests"}},
            )
        raise hx_sync.ReadTimeout("anthropic timeout", request=request)

    client = anthropic.Anthropic(
        api_key="sk-ant-fake",
        max_retries=0,
        http_client=hx_sync.Client(transport=hx_sync.MockTransport(sync_handler)),
    )

    with llm_inspector.span("anth_root") as s:
        anth_span_id = s.span_id
        msg = client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=128,
            messages=[{"role": "user", "content": "Weather Tokyo"}],
        )
    assert msg.usage.input_tokens == 18

    mode["step"] = "401"
    with pytest.raises(anthropic.AuthenticationError):
        client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=32,
            messages=[{"role": "user", "content": "x"}],
        )

    mode["step"] = "429"
    with pytest.raises(anthropic.RateLimitError):
        client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=32,
            messages=[{"role": "user", "content": "x"}],
        )

    mode["step"] = "timeout"
    with pytest.raises(anthropic.APITimeoutError):
        client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=32,
            messages=[{"role": "user", "content": "x"}],
        )

    # Async Anthropic
    async def async_handler(request):
        return hx_async.Response(
            200,
            json={
                "id": "msg_a1",
                "type": "message",
                "role": "assistant",
                "model": "claude-3-5-sonnet-20241022",
                "content": [{"type": "text", "text": "Async Claude"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 6},
            },
        )

    aclient = anthropic.AsyncAnthropic(
        api_key="sk-ant-fake",
        max_retries=0,
        http_client=hx_async.AsyncClient(transport=hx_async.MockTransport(async_handler)),
    )
    amsg = await aclient.messages.create(
        model="claude-3-5-sonnet-20241022",
        max_tokens=32,
        messages=[{"role": "user", "content": "hi"}],
    )
    assert amsg.content[0].text == "Async Claude"

    llm_inspector.flush(timeout=3.0)

    llm_rows = [r for r in _fetch_all_traces() if r["span_type"] == "llm_call"]
    assert len(llm_rows) == 5

    r0 = llm_rows[0]
    assert r0["provider"] == "anthropic"
    assert r0["model"] == "claude-3-5-sonnet-20241022"
    assert r0["prompt_tokens"] == 18
    assert r0["completion_tokens"] == 9
    assert r0["status"] == "ok"
    assert r0["parent_trace_id"] == anth_span_id
    assert r0["root_trace_id"] == anth_span_id
    assert json.loads(r0["tool_calls"])[0]["name"] == "lookup_weather"

    r401 = llm_rows[1]
    assert r401["status"] == "error"
    assert r401["failure_type"] == "AuthenticationError"
    assert "sk-ant-api03-FakeAnthropicSecret123456" not in r401["error_message"]
    assert "[REDACTED]" in r401["error_message"]

    assert llm_rows[2]["status"] == "error" and llm_rows[2]["failure_type"] == "RateLimitError"
    assert llm_rows[3]["status"] == "error" and llm_rows[3]["failure_type"] == "APITimeoutError"
    assert llm_rows[4]["provider"] == "anthropic" and llm_rows[4]["status"] == "ok"


# ===========================================================================
# 3. Cohere (real SDK + httpx MockTransport)
# ===========================================================================


async def test_cohere_real_sdk_sync_async_tools_spans_errors(auto_inspector):
    import inspect
    cohere = pytest.importorskip("cohere")
    import httpx

    llm_inspector.configure(redact_api_keys=True)
    mode = {"step": "ok"}

    def sync_handler(request):
        step = mode["step"]
        if step == "ok":
            return httpx.Response(
                200,
                json={
                    "id": "coh-1",
                    "finish_reason": "TOOL_CALL",
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "Calling tool"}],
                        "tool_calls": [
                            {
                                "id": "tc_coh_1",
                                "type": "function",
                                "function": {"name": "search_docs", "arguments": '{"q": "llm"}'},
                            }
                        ],
                    },
                    "usage": {"tokens": {"input_tokens": 12, "output_tokens": 8}},
                },
            )
        if step == "401":
            return httpx.Response(
                401,
                json={"message": "invalid api token: Bearer fake-cohere-secret-token-123456"},
            )
        if step == "429":
            return httpx.Response(429, json={"message": "too many requests"})
        raise httpx.ReadTimeout("cohere timeout", request=request)

    sync_kwargs = {
        "api_key": "fake-cohere",
        "httpx_client": httpx.Client(transport=httpx.MockTransport(sync_handler)),
    }
    if "max_retries" in inspect.signature(cohere.ClientV2.__init__).parameters:
        sync_kwargs["max_retries"] = 0
    client = cohere.ClientV2(**sync_kwargs)

    with llm_inspector.span("coh_root") as s:
        coh_span_id = s.span_id
        resp = client.chat(
            model="command-r-plus",
            messages=[{"role": "user", "content": "Search docs"}],
        )
    assert resp.message.content[0].text == "Calling tool"

    chat_kwargs = (
        {"request_options": {"max_retries": 0}}
        if "request_options" in inspect.signature(client.chat).parameters
        else {}
    )
    for err_step in ("401", "429", "timeout"):
        mode["step"] = err_step
        with pytest.raises(Exception):
            client.chat(
                model="command-r-plus",
                messages=[{"role": "user", "content": "x"}],
                **chat_kwargs,
            )

    async def async_handler(request):
        return httpx.Response(
            200,
            json={
                "id": "coh-a1",
                "finish_reason": "COMPLETE",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Async Cohere"}],
                },
                "usage": {"tokens": {"input_tokens": 6, "output_tokens": 3}},
            },
        )

    async_kwargs = {
        "api_key": "fake-cohere",
        "httpx_client": httpx.AsyncClient(transport=httpx.MockTransport(async_handler)),
    }
    if "max_retries" in inspect.signature(cohere.AsyncClientV2.__init__).parameters:
        async_kwargs["max_retries"] = 0
    aclient = cohere.AsyncClientV2(**async_kwargs)
    aresp = await aclient.chat(
        model="command-r-plus",
        messages=[{"role": "user", "content": "hi"}],
    )
    assert aresp.message.content[0].text == "Async Cohere"

    llm_inspector.flush(timeout=3.0)

    llm_rows = [r for r in _fetch_all_traces() if r["span_type"] == "llm_call"]
    assert len(llm_rows) == 5

    r0 = llm_rows[0]
    assert r0["provider"] == "cohere"
    assert r0["model"] == "command-r-plus"
    assert r0["prompt_tokens"] == 12
    assert r0["completion_tokens"] == 8
    assert r0["status"] == "ok"
    assert r0["parent_trace_id"] == coh_span_id
    assert r0["root_trace_id"] == coh_span_id
    assert json.loads(r0["tool_calls"])[0]["function"]["name"] == "search_docs"

    r401 = llm_rows[1]
    assert r401["status"] == "error"
    assert "fake-cohere-secret-token-123456" not in r401["error_message"]
    assert "[REDACTED]" in r401["error_message"]

    assert llm_rows[2]["status"] == "error"
    assert llm_rows[3]["status"] == "error" and "Timeout" in llm_rows[3]["failure_type"]
    assert llm_rows[4]["provider"] == "cohere" and llm_rows[4]["status"] == "ok"


# ===========================================================================
# 4. Google Gemini (real google-genai SDK + httpx MockTransport)
# ===========================================================================


def test_gemini_real_sdk_sync_tools_spans_and_errors(auto_inspector, monkeypatch):
    genai = pytest.importorskip("google.genai")
    from google.genai import types
    import httpx

    llm_inspector.configure(redact_api_keys=True)
    mode = {"step": "ok"}

    def handler(request):
        step = mode["step"]
        if step == "ok":
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "Calculating..."},
                                    {"functionCall": {"name": "calc", "args": {"x": 2}}},
                                ],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 14,
                        "candidatesTokenCount": 8,
                        "totalTokenCount": 22,
                    },
                },
            )
        if step == "401":
            return httpx.Response(
                401,
                json={
                    "error": {
                        "code": 401,
                        "message": "API key not valid: AIzaSyFakeGeminiKey1234567890AbCdEfGhIj",
                        "status": "UNAUTHENTICATED",
                    }
                },
            )
        if step == "429":
            return httpx.Response(
                429,
                json={"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
            )
        raise httpx.ReadTimeout("gemini timeout", request=request)

    http_fields = getattr(types.HttpOptions, "model_fields", {})
    if "httpx_client" in http_fields:
        client = genai.Client(
            api_key="AIzaSyFakeClientKey",
            http_options=types.HttpOptions(
                httpx_client=httpx.Client(transport=httpx.MockTransport(handler))
            ),
        )
    else:
        import requests

        def fake_requests_request(self, method, url, **kwargs):
            req = httpx.Request(method=method, url=url, headers=kwargs.get("headers"))
            try:
                hx_resp = handler(req)
            except httpx.ReadTimeout as exc:
                raise requests.exceptions.ReadTimeout(str(exc)) from exc
            resp = requests.Response()
            resp.status_code = hx_resp.status_code
            resp._content = hx_resp.content
            resp.headers.update(hx_resp.headers)
            resp.url = url
            return resp

        monkeypatch.setattr(requests.Session, "request", fake_requests_request)
        client = genai.Client(api_key="AIzaSyFakeClientKey")

    with llm_inspector.span("gem_root") as s:
        gem_span_id = s.span_id
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents="Compute x=2",
        )
    assert "Calculating" in resp.text

    for err_step in ("401", "429", "timeout"):
        mode["step"] = err_step
        with pytest.raises(Exception):
            client.models.generate_content(model="gemini-2.5-flash", contents="x")

    llm_inspector.flush(timeout=3.0)

    llm_rows = [r for r in _fetch_all_traces() if r["span_type"] == "llm_call"]
    assert len(llm_rows) == 4

    r0 = llm_rows[0]
    assert r0["provider"] == "gemini"
    assert r0["model"] == "gemini-2.5-flash"
    assert r0["prompt_tokens"] == 14
    assert r0["completion_tokens"] == 8
    assert r0["status"] == "ok"
    assert r0["parent_trace_id"] == gem_span_id
    assert r0["root_trace_id"] == gem_span_id
    assert json.loads(r0["tool_calls"])[0]["name"] == "calc"

    r401 = llm_rows[1]
    assert r401["status"] == "error"
    assert "AIzaSyFakeGeminiKey1234567890AbCdEfGhIj" not in r401["error_message"]
    assert "[REDACTED]" in r401["error_message"]

    assert llm_rows[2]["status"] == "error"
    assert llm_rows[3]["status"] == "error"


# ===========================================================================
# 5. AWS Bedrock (real boto3 + botocore.stub.Stubber)
# ===========================================================================


def test_bedrock_real_sdk_stubber_success_spans_and_errors(auto_inspector):
    boto3 = pytest.importorskip("boto3")
    from botocore.exceptions import ClientError, ReadTimeoutError
    from botocore.stub import Stubber

    llm_inspector.configure(redact_api_keys=True)

    raw_client = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        aws_access_key_id="AKIAFAKE000000000000",
        aws_secret_access_key="fake-secret",
    )
    stubber = Stubber(raw_client)

    stubber.add_response(
        "converse",
        {
            "output": {"message": {"role": "assistant", "content": [{"text": "Bedrock reply"}]}},
            "stopReason": "end_turn",
            "usage": {"inputTokens": 21, "outputTokens": 9, "totalTokens": 30},
            "metrics": {"latencyMs": 55},
        },
        expected_params={
            "modelId": "anthropic.claude-3-5-sonnet-20241022-v2:0",
            "messages": [{"role": "user", "content": [{"text": "Hello Bedrock"}]}],
        },
    )
    stubber.add_client_error(
        "converse",
        service_error_code="AccessDeniedException",
        service_message="Access denied for key AKIAIOSFODNN7EXAMPLE",
        http_status_code=401,
    )
    stubber.add_client_error(
        "converse",
        service_error_code="ThrottlingException",
        service_message="Rate exceeded",
        http_status_code=429,
    )

    wrapped = llm_inspector.wrap_bedrock(raw_client)

    with stubber:
        with llm_inspector.span("bedrock_root") as s:
            bed_span_id = s.span_id
            resp = wrapped.converse(
                modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "Hello Bedrock"}]}],
            )
        assert resp["output"]["message"]["content"][0]["text"] == "Bedrock reply"

        with pytest.raises(ClientError):
            wrapped.converse(
                modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "x"}]}],
            )

        with pytest.raises(ClientError):
            wrapped.converse(
                modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "y"}]}],
            )

    # Also simulate botocore ReadTimeoutError via before-send event on real client
    def raise_timeout(**kwargs):
        raise ReadTimeoutError(endpoint_url="https://bedrock-runtime.us-east-1.amazonaws.com")

    raw_client.meta.events.register("before-send.bedrock-runtime.Converse", raise_timeout)
    with pytest.raises(ReadTimeoutError):
        wrapped.converse(
            modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
            messages=[{"role": "user", "content": [{"text": "timeout"}]}],
        )

    llm_inspector.flush(timeout=3.0)

    llm_rows = [r for r in _fetch_all_traces() if r["span_type"] == "llm_call"]
    assert len(llm_rows) == 4

    r0 = llm_rows[0]
    assert r0["provider"] == "bedrock"
    assert r0["model"] == "anthropic.claude-3-5-sonnet-20241022-v2:0"
    assert r0["prompt_tokens"] == 21
    assert r0["completion_tokens"] == 9
    assert r0["status"] == "ok"
    assert r0["parent_trace_id"] == bed_span_id
    assert r0["root_trace_id"] == bed_span_id

    r401 = llm_rows[1]
    assert r401["status"] == "error"
    assert r401["failure_type"] in ("ClientError", "AccessDeniedException")
    assert "AKIAIOSFODNN7EXAMPLE" not in r401["error_message"]
    assert "[REDACTED]" in r401["error_message"]

    assert llm_rows[2]["status"] == "error"
    assert llm_rows[2]["failure_type"] in ("ClientError", "ThrottlingException")
    assert llm_rows[3]["status"] == "error" and llm_rows[3]["failure_type"] == "ReadTimeoutError"
