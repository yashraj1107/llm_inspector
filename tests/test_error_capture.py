"""Tests for capturing failed SDK calls across all provider patches (Task 1)."""

import asyncio
import json
import sys
import types
from unittest import mock

import pytest

import llm_inspector
from llm_inspector.config import _config, configure
from llm_inspector.redaction import redact_event


# ---------------------------------------------------------------------------
# Custom provider-style exceptions (rate limit, auth, timeout, connection)
# ---------------------------------------------------------------------------

class RateLimitError(Exception):
    pass


class AuthenticationError(Exception):
    pass


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


# ---------------------------------------------------------------------------
# Helpers to install fake SDK modules into sys.modules for isolated testing
# ---------------------------------------------------------------------------

def _install_fake_openai(monkeypatch):
    openai_pkg = types.ModuleType("openai")
    resources_pkg = types.ModuleType("openai.resources")
    chat_pkg = types.ModuleType("openai.resources.chat")
    completions_mod = types.ModuleType("openai.resources.chat.completions")

    class Completions:
        def __init__(self, base_url="https://api.openai.com/v1"):
            self._client = types.SimpleNamespace(base_url=base_url)

        def create(self, *args, **kwargs):
            raise AssertionError("unpatched create called")

    class AsyncCompletions:
        def __init__(self, base_url="https://api.openai.com/v1"):
            self._client = types.SimpleNamespace(base_url=base_url)

        async def create(self, *args, **kwargs):
            raise AssertionError("unpatched async create called")

    completions_mod.Completions = Completions
    completions_mod.AsyncCompletions = AsyncCompletions

    for name, mod in [
        ("openai", openai_pkg),
        ("openai.resources", resources_pkg),
        ("openai.resources.chat", chat_pkg),
        ("openai.resources.chat.completions", completions_mod),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)

    return completions_mod


def _install_fake_anthropic(monkeypatch):
    anthropic_pkg = types.ModuleType("anthropic")
    resources_pkg = types.ModuleType("anthropic.resources")
    messages_mod = types.ModuleType("anthropic.resources.messages")

    class Messages:
        def create(self, *args, **kwargs):
            raise AssertionError("unpatched anthropic create called")

    class AsyncMessages:
        async def create(self, *args, **kwargs):
            raise AssertionError("unpatched anthropic async create called")

    messages_mod.Messages = Messages
    messages_mod.AsyncMessages = AsyncMessages

    for name, mod in [
        ("anthropic", anthropic_pkg),
        ("anthropic.resources", resources_pkg),
        ("anthropic.resources.messages", messages_mod),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)

    return messages_mod


def _install_fake_gemini(monkeypatch):
    google_pkg = types.ModuleType("google")
    genai_pkg = types.ModuleType("google.genai")
    models_mod = types.ModuleType("google.genai.models")

    class Models:
        def generate_content(self, *args, **kwargs):
            raise AssertionError("unpatched gemini generate_content called")

    models_mod.Models = Models

    for name, mod in [
        ("google", google_pkg),
        ("google.genai", genai_pkg),
        ("google.genai.models", models_mod),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)

    return models_mod


def _install_fake_cohere(monkeypatch):
    cohere_mod = types.ModuleType("cohere")

    class ClientV2:
        def chat(self, *args, **kwargs):
            raise AssertionError("unpatched cohere chat called")

    class AsyncClientV2:
        async def chat(self, *args, **kwargs):
            raise AssertionError("unpatched cohere async chat called")

    cohere_mod.ClientV2 = ClientV2
    cohere_mod.AsyncClientV2 = AsyncClientV2
    monkeypatch.setitem(sys.modules, "cohere", cohere_mod)
    return cohere_mod


@pytest.fixture(autouse=True)
def reset_config_and_patch_flags(monkeypatch):
    _config.clear()
    import llm_inspector.patches.openai_patch as op
    import llm_inspector.patches.anthropic_patch as ap
    import llm_inspector.patches.gemini_patch as gp
    import llm_inspector.patches.cohere_patch as cp

    monkeypatch.setattr(op, "_real_create", op._real_create)
    monkeypatch.setattr(op, "_real_async_create", op._real_async_create)
    monkeypatch.setattr(op, "_patched", False)

    monkeypatch.setattr(ap, "_real_create", ap._real_create)
    monkeypatch.setattr(ap, "_real_async_create", ap._real_async_create)
    monkeypatch.setattr(ap, "_patched", False)

    monkeypatch.setattr(gp, "_real_generate", gp._real_generate)
    monkeypatch.setattr(gp, "_patched", False)

    monkeypatch.setattr(cp, "_real_chat", cp._real_chat)
    monkeypatch.setattr(cp, "_real_async_chat", cp._real_async_chat)
    monkeypatch.setattr(cp, "_patched", False)
    yield
    _config.clear()


@pytest.fixture
def captured_events(monkeypatch):
    events = []

    def fake_enqueue(event):
        # Run through redact_event just like queue_worker.enqueue_event does
        events.append(redact_event(dict(event)))

    import llm_inspector.queue_worker as qw
    monkeypatch.setattr(qw, "enqueue_event", fake_enqueue)
    return events


# ---------------------------------------------------------------------------
# Tests: OpenAI (sync, async, sync stream, async stream)
# ---------------------------------------------------------------------------

def test_openai_sync_error_and_redaction(monkeypatch, captured_events):
    completions_mod = _install_fake_openai(monkeypatch)
    secret_key = "sk-abcdefghijklmnopqrstuvwxyz12345"
    err = AuthenticationError(f"Incorrect API key provided: {secret_key}")

    def failing_create(self, *args, **kwargs):
        raise err

    completions_mod.Completions.create = failing_create

    from llm_inspector.patches.openai_patch import patch_openai
    patch_openai()

    configure(redact_api_keys=True)
    client = completions_mod.Completions(base_url="https://api.openai.com/v1")

    with llm_inspector.span("outer_span") as s:
        with pytest.raises(AuthenticationError) as exc_info:
            client.create(model="gpt-4o", messages=[{"role": "user", "content": "hi"}])
        assert exc_info.value is err

    # 1 event for openai error + 1 event for outer_span
    err_events = [e for e in captured_events if e["provider"] == "openai"]
    assert len(err_events) == 1
    evt = err_events[0]
    assert evt["status"] == "error"
    assert evt["failure_type"] == "AuthenticationError"
    assert secret_key not in evt["error_message"]
    assert "[REDACTED]" in evt["error_message"]
    assert evt["redacted"] == 1
    assert evt["model"] == "gpt-4o"
    assert evt["latency_ms"] >= 0
    assert json.loads(evt["request_json"])["model"] == "gpt-4o"
    assert evt["parent_trace_id"] == s.span_id
    assert evt["root_trace_id"] == s.span_id


def test_openai_async_error_propagation(monkeypatch, captured_events):
    completions_mod = _install_fake_openai(monkeypatch)
    err = RateLimitError("Rate limit exceeded for user@example.com")

    async def failing_async_create(self, *args, **kwargs):
        raise err

    completions_mod.AsyncCompletions.create = failing_async_create

    from llm_inspector.patches.openai_patch import patch_openai
    patch_openai()
    configure(redact_emails=True)

    client = completions_mod.AsyncCompletions(base_url="https://api.deepseek.com")

    async def run():
        with llm_inspector.span("async_span") as s:
            with pytest.raises(RateLimitError) as exc_info:
                await client.create(model="deepseek-chat", messages=[{"role": "user", "content": "hi"}])
            assert exc_info.value is err
            return s.span_id

    span_id = asyncio.run(run())
    err_events = [e for e in captured_events if e["provider"] == "deepseek"]
    assert len(err_events) == 1
    evt = err_events[0]
    assert evt["status"] == "error"
    assert evt["failure_type"] == "RateLimitError"
    assert "user@example.com" not in evt["error_message"]
    assert "[REDACTED]" in evt["error_message"]
    assert evt["parent_trace_id"] == span_id
    assert evt["root_trace_id"] == span_id


def test_openai_sync_mid_stream_error(monkeypatch, captured_events):
    completions_mod = _install_fake_openai(monkeypatch)
    err = APIConnectionError("Stream disconnected mid-response")

    def make_chunk(text):
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=text))],
            usage=None,
        )

    def stream_create(self, *args, **kwargs):
        def gen():
            yield make_chunk("Hello ")
            raise err
        return gen()

    completions_mod.Completions.create = stream_create

    from llm_inspector.patches.openai_patch import patch_openai
    patch_openai()

    client = completions_mod.Completions()
    stream = client.create(model="gpt-4o", messages=[{"role": "user", "content": "hi"}], stream=True)

    received = []
    with pytest.raises(APIConnectionError) as exc_info:
        for chunk in stream:
            received.append(chunk.choices[0].delta.content)
    assert exc_info.value is err
    assert received == ["Hello "]

    err_events = [e for e in captured_events if e["provider"] == "openai"]
    assert len(err_events) == 1
    evt = err_events[0]
    assert evt["status"] == "error"
    assert evt["failure_type"] == "APIConnectionError"
    assert "Stream disconnected" in evt["error_message"]
    assert evt["ttft_ms"] is not None


def test_openai_async_mid_stream_error(monkeypatch, captured_events):
    completions_mod = _install_fake_openai(monkeypatch)
    err = APITimeoutError("Async stream timed out")

    def make_chunk(text):
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=text))],
            usage=None,
        )

    async def async_stream_create(self, *args, **kwargs):
        async def agen():
            yield make_chunk("Part 1")
            raise err
        return agen()

    completions_mod.AsyncCompletions.create = async_stream_create

    from llm_inspector.patches.openai_patch import patch_openai
    patch_openai()

    client = completions_mod.AsyncCompletions()

    async def run():
        stream = await client.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "hi"}],
            stream=True,
        )
        got = []
        with pytest.raises(APITimeoutError) as exc_info:
            async for chunk in stream:
                got.append(chunk.choices[0].delta.content)
        assert exc_info.value is err
        assert got == ["Part 1"]

    asyncio.run(run())
    err_events = [e for e in captured_events if e["provider"] == "openai"]
    assert len(err_events) == 1
    assert err_events[0]["status"] == "error"
    assert err_events[0]["failure_type"] == "APITimeoutError"
    assert err_events[0]["ttft_ms"] is not None


# ---------------------------------------------------------------------------
# Tests: Anthropic (sync & async), Gemini, Cohere (sync & async), Bedrock
# ---------------------------------------------------------------------------

def test_anthropic_sync_and_async_errors(monkeypatch, captured_events):
    messages_mod = _install_fake_anthropic(monkeypatch)
    sync_err = APITimeoutError("Request timed out with secret sk-1234567890abcdefghij12345")
    async_err = RateLimitError("Too many requests")

    def failing_sync(self, *args, **kwargs):
        raise sync_err

    async def failing_async(self, *args, **kwargs):
        raise async_err

    messages_mod.Messages.create = failing_sync
    messages_mod.AsyncMessages.create = failing_async

    from llm_inspector.patches.anthropic_patch import patch_anthropic
    patch_anthropic()
    configure(redact_api_keys=True)

    sync_client = messages_mod.Messages()
    with pytest.raises(APITimeoutError) as exc_info:
        sync_client.create(model="claude-3-5-sonnet-20241022", messages=[{"role": "user", "content": "hi"}])
    assert exc_info.value is sync_err

    async_client = messages_mod.AsyncMessages()

    async def run_async():
        with pytest.raises(RateLimitError) as exc_info:
            await async_client.create(model="claude-3-5-sonnet-20241022", messages=[{"role": "user", "content": "hi"}])
        assert exc_info.value is async_err

    asyncio.run(run_async())

    anth_events = [e for e in captured_events if e["provider"] == "anthropic"]
    assert len(anth_events) == 2
    assert anth_events[0]["failure_type"] == "APITimeoutError"
    assert "sk-1234567890abcdefghij12345" not in anth_events[0]["error_message"]
    assert "[REDACTED]" in anth_events[0]["error_message"]
    assert anth_events[1]["failure_type"] == "RateLimitError"


def test_gemini_error_capture(monkeypatch, captured_events):
    models_mod = _install_fake_gemini(monkeypatch)
    secret = "AIza" + "A1234" * 7  # AIza + 35 chars (39 total)
    err = AuthenticationError(f"API key not valid: {secret}")

    def failing_gen(self, *args, **kwargs):
        raise err

    models_mod.Models.generate_content = failing_gen

    from llm_inspector.patches.gemini_patch import patch_gemini
    patch_gemini()
    configure(redact_api_keys=True)

    client = models_mod.Models()
    with pytest.raises(AuthenticationError) as exc_info:
        client.generate_content(model="gemini-1.5-pro", contents="hello")
    assert exc_info.value is err

    gem_events = [e for e in captured_events if e["provider"] == "gemini"]
    assert len(gem_events) == 1
    assert gem_events[0]["status"] == "error"
    assert gem_events[0]["failure_type"] == "AuthenticationError"
    assert secret not in gem_events[0]["error_message"]
    assert "[REDACTED]" in gem_events[0]["error_message"]


def test_cohere_sync_and_async_errors(monkeypatch, captured_events):
    cohere_mod = _install_fake_cohere(monkeypatch)
    sync_err = APIConnectionError("Connection reset")
    async_err = RateLimitError("Rate limit hit")

    def failing_chat(self, *args, **kwargs):
        raise sync_err

    async def failing_async_chat(self, *args, **kwargs):
        raise async_err

    cohere_mod.ClientV2.chat = failing_chat
    cohere_mod.AsyncClientV2.chat = failing_async_chat

    from llm_inspector.patches.cohere_patch import patch_cohere
    patch_cohere()

    with pytest.raises(APIConnectionError) as exc_info:
        cohere_mod.ClientV2().chat(model="command-r-plus", messages=[{"role": "user", "content": "hi"}])
    assert exc_info.value is sync_err

    async def run_async():
        with pytest.raises(RateLimitError) as exc_info:
            await cohere_mod.AsyncClientV2().chat(model="command-r-plus", messages=[{"role": "user", "content": "hi"}])
        assert exc_info.value is async_err

    asyncio.run(run_async())

    coh_events = [e for e in captured_events if e["provider"] == "cohere"]
    assert len(coh_events) == 2
    assert coh_events[0]["failure_type"] == "APIConnectionError"
    assert coh_events[1]["failure_type"] == "RateLimitError"


def test_bedrock_error_capture(monkeypatch, captured_events):
    err = APITimeoutError("Bedrock read timeout for user@example.com")
    mock_client = mock.MagicMock()
    mock_client.converse.side_effect = err

    configure(redact_emails=True)
    wrapped = llm_inspector.wrap_bedrock(mock_client)

    with llm_inspector.span("bedrock_parent") as s:
        with pytest.raises(APITimeoutError) as exc_info:
            wrapped.converse(
                modelId="anthropic.claude-3-5-sonnet-20241022-v2:0",
                messages=[{"role": "user", "content": [{"text": "hello"}]}],
            )
        assert exc_info.value is err

    bed_events = [e for e in captured_events if e["provider"] == "bedrock"]
    assert len(bed_events) == 1
    evt = bed_events[0]
    assert evt["status"] == "error"
    assert evt["failure_type"] == "APITimeoutError"
    assert evt["model"] == "anthropic.claude-3-5-sonnet-20241022-v2:0"
    assert "user@example.com" not in evt["error_message"]
    assert "[REDACTED]" in evt["error_message"]
    assert evt["parent_trace_id"] == s.span_id
    assert evt["root_trace_id"] == s.span_id


# ---------------------------------------------------------------------------
# Tests: error_sample_rate & fail-open capture safety
# ---------------------------------------------------------------------------

def test_error_sample_rate_respected(monkeypatch, captured_events):
    completions_mod = _install_fake_openai(monkeypatch)
    completions_mod.Completions.create = lambda self, *a, **kw: (_ for _ in ()).throw(RateLimitError("429"))

    from llm_inspector.patches.openai_patch import patch_openai
    patch_openai()

    configure(sample_rate=1.0, error_sample_rate=0.0)
    with pytest.raises(RateLimitError):
        completions_mod.Completions().create(model="gpt-4o", messages=[])
    assert len(captured_events) == 0

    configure(sample_rate=0.0, error_sample_rate=1.0)
    with pytest.raises(RateLimitError):
        completions_mod.Completions().create(model="gpt-4o", messages=[])
    assert len(captured_events) == 1


def test_capture_failure_never_masks_original_exception(monkeypatch):
    completions_mod = _install_fake_openai(monkeypatch)
    original_err = AuthenticationError("real SDK failure")
    completions_mod.Completions.create = lambda self, *a, **kw: (_ for _ in ()).throw(original_err)

    import llm_inspector.queue_worker as qw
    monkeypatch.setattr(qw, "enqueue_event", mock.MagicMock(side_effect=RuntimeError("queue exploded")))

    from llm_inspector.patches.openai_patch import patch_openai
    patch_openai()

    with pytest.raises(AuthenticationError) as exc_info:
        completions_mod.Completions().create(model="gpt-4o", messages=[])
    assert exc_info.value is original_err
