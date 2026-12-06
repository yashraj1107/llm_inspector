# Provider Support Matrix

This matrix reflects exact behavior verified by automated tests in [tests/test_real_sdk_integration.py](../tests/test_real_sdk_integration.py) and [tests/test_streaming_support_matrix.py](../tests/test_streaming_support_matrix.py).

## Summary

| Provider | Patched Entry Point(s) | Sync | Async | Streaming | Error Capture | Tool Calls | Notes |
|---|---|---|---|---|---|---|---|
| **OpenAI** (and OpenAI-compatible: DeepSeek, Groq, Mistral, Perplexity, Together, OpenRouter, Fireworks, Ollama, Azure OpenAI) | `openai.resources.chat.completions.Completions.create`<br>`AsyncCompletions.create` | Supported | Supported | Supported (`stream=True` sync & async, captures content, tokens, TTFT, mid-stream errors) | Supported (initial call + mid-stream failures, redacted) | Supported | Only `chat.completions.create` is patched (`responses.create` is not patched). |
| **Anthropic** | `anthropic.resources.messages.Messages.create`<br>`AsyncMessages.create` | Supported | Supported | **Unsupported** (`messages.create(stream=True)` logs empty body/tokens before iteration; `messages.stream()` is unpatched) | Supported (non-streaming calls, redacted) | Supported (`tool_use` blocks) | Verified via strict xfail tests in `test_streaming_support_matrix.py`. |
| **Google Gemini** (`google-genai`) | `google.genai.models.Models.generate_content` | Supported | **Unsupported** (`client.aio.models.generate_content` is unpatched) | **Unsupported** (`generate_content_stream` is unpatched) | Supported (sync calls, redacted) | Supported (`function_call` parts) | Uses sync `Models.generate_content` only. |
| **Cohere** (`cohere>=5.8.0`) | `cohere.ClientV2.chat`<br>`cohere.AsyncClientV2.chat` | Supported | Supported | **Unsupported** (`chat_stream` is unpatched) | Supported (sync & async `chat`, redacted) | Supported (`tool_calls`) | Requires Cohere SDK v2 (`ClientV2` / `AsyncClientV2`, introduced in `5.8.0`). |
| **AWS Bedrock** (`boto3>=1.34.116`) | Explicit `llm_inspector.wrap_bedrock(client)` wrapping `client.converse` | Supported (`converse`) | N/A (`boto3` is sync; `aioboto3` unsupported) | **Unsupported** (`converse_stream` and `invoke_model_with_response_stream` are unpatched) | Supported (`converse` failures, redacted) | Not extracted (captures text blocks & token usage only) | `invoke_model` is not wrapped (`wrap_bedrock` wraps `converse` only). |

## Verified SDK Versions & Minimums

Tested with:
- `openai==3.65.0` (minimum: `openai>=1.26.0`, required for `anyio>=4` compatibility and `stream_options`)
- `anthropic==2.17.0` (minimum: `anthropic>=0.30`; `tool_use` available from `0.25.0+`)
- `cohere==7.3.2` (minimum: `cohere>=5.8.0`, when `ClientV2`/`AsyncClientV2` was introduced)
- `google-genai==3.7.0` (minimum: `google-genai>=1.4.0`, required for `response.text` access alongside `functionCall` parts)
- `boto3==1.44.19` / `botocore==1.44.19` (minimum: `boto3>=1.34.116`, when `bedrock-runtime` `Converse` was introduced)
