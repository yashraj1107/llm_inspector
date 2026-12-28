# Frequently Asked Questions (FAQ)

### Why not Langfuse, LangSmith, or Arize Phoenix?

Those tools are designed for teams and production systems: hosted dashboards, multi-user workspaces, RBAC, SSO, long-term analytics storage, and large-scale evaluation pipelines. `llm_inspector` solves a smaller, single-developer workflow: you want `pip install`, two lines of Python (`llm_inspector.auto()`), one local SQLite file (`llm_inspector_data/traces.db`), and immediate request/response inspection and replay diffs without Docker containers or cloud accounts. Use `llm_inspector` for local development and debugging; use Langfuse, LangSmith, or Phoenix when you need team collaboration or production observability.

---

### Is my data sent anywhere?

**Passive capture sends no telemetry anywhere.** Captured traces stay on disk in your configured SQLite database (`llm_inspector_data/traces.db` by default).

However, **interactive features explicitly make outbound HTTP requests** to providers or URLs you configure:
- **Prompt Replay** and **Side-by-Side Compare** call your configured provider endpoints/API keys (`openai`, `anthropic`, `gemini`, `deepseek`, `cohere`, `bedrock`, or custom OpenAI-compatible URLs).
- **`llm_judge` dataset evaluations** call the configured evaluator model.
- **Budget & anomaly alerts** POST JSON payloads if you configure `notify_webhook` or `notify_slack` URLs.

The UI ships with zero external font/CDN imports (`style.css` uses local system fonts).

---

### How does redaction work, and where does it fail?

When enabled (`llm_inspector.configure(redact_api_keys=True, ...)`), `redact_event()` runs **once in the caller thread before the event enters the in-memory queue**, so raw matched secrets never sit in memory in the queue worker.

It performs two steps:
1. Scrubs sensitive JSON fields (`api_key`, `api-key`, `x-api-key`, `x-goog-api-key`, `x-auth-token`, `authorization`, `proxy-authorization`) and keys containing `auth`/`key`/`token`/`secret` inside `headers`, `default_headers`, and `extra_headers` in serialized `request_json`.
2. Runs regex substitution on `request_json`, `response_json`, and `error_message` for `BUILTIN_PATTERNS` (`api_key` prefixes like `sk-`, `sk-proj-`, `sk-ant-`, `sk-or-`, `AIza`, `gsk_`, `xai-`, `ghp_`, `gho_`, `github_pat_`, AWS `AKIA`/`ASIA`, Slack `xox*`, `Bearer`/`Authorization:` headers, and JWTs; plus optional `email`, `phone`, `credit_card`, `ssn`, `ip_address`) and `custom_redact_patterns`.

**Where it fails**: Regex- and key-name-based redaction is **best-effort defense-in-depth, not a compliance/DLP boundary**:
- **False negatives**: Novel or proprietary token formats, multi-part secrets, or sensitive context written in ordinary prose or custom JSON keys will not be matched unless covered by `custom_redact_patterns`.
- **False positives**: Arbitrary strings matching IPv4, email, or `sk-` patterns in model outputs or code snippets can be replaced with `[REDACTED]`.

---

### What is NOT captured yet?

Verified in [docs/SUPPORT_MATRIX.md](SUPPORT_MATRIX.md) and pinned by strict `xfail` tests in [tests/test_streaming_support_matrix.py](../tests/test_streaming_support_matrix.py):
- **OpenAI**: `responses.create` is not patched (only `chat.completions.create` sync/async/streaming is captured).
- **Anthropic**: `messages.create(stream=True)` records empty body/tokens before iteration and `messages.stream()` is unpatched.
- **Google Gemini**: `models.generate_content_stream` (streaming) and `client.aio.models.generate_content` (async) are unpatched.
- **Cohere**: `ClientV2.chat_stream` and `AsyncClientV2.chat_stream` are unpatched.
- **AWS Bedrock**: `wrap_bedrock(client)` wraps sync `converse` only; `converse_stream`, `invoke_model`, and `aioboto3` are unsupported, and tool-use blocks are not extracted.

---

### What is the performance overhead?

Measured using [benchmarks/overhead.py](../benchmarks/overhead.py) on Windows 11 x64 with Python `3.14.7` against an in-process mocked OpenAI `Completions.create` call (no network I/O):

- **Unpatched baseline (10,000 calls)**: `0.36 µs` mean (`p50=0.40 µs`, `p99=0.40 µs`)
- **Patched capture only, default config (10,000 calls)**: `17.27 µs` mean (`+16.92 µs` mean, `p50=16.10 µs`, `p99=28.10 µs`)
- **Queue saturation (`put_nowait` drop at 10,000-event cap, 10,000 calls)**: `16.75 µs` mean (`p50=16.50 µs`, `p99=25.90 µs`)
- **All 6 built-in redaction rules enabled (200 calls per size, synthetic secret/PII payload)**:
  - `1 KB`: `116.92 µs` mean (`p50=111.90 µs`, `p99=251.30 µs`)
  - `50 KB`: `3.47 ms` (`3473.27 µs`) mean (`p50=3421.10 µs`, `p99=4235.60 µs`)
  - `200 KB`: `14.06 ms` (`14055.41 µs`) mean (`p50=13872.30 µs`, `p99=15875.20 µs`)

---

### Is it safe to run the UI on a server?

By default, `llm-inspector ui` binds strictly to `127.0.0.1:8765`, validates `Host` and same-origin `Origin` headers, requires `Content-Type: application/json` on state-changing requests, disables wildcard CORS, and sets strict CSP/anti-framing headers.

If you intentionally bind to a non-loopback address (`--host 0.0.0.0` or a LAN/VPN IP):
- Authentication is **required** (`--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN`); the CLI exits with status `1` without a token.
- Set `LLM_INSPECTOR_ALLOWED_HOSTS` if clients connect using a specific hostname or reverse-proxy `Host` header.
- **Always terminate TLS in front of the dashboard** (SSH port forwarding, Tailscale, or an HTTPS reverse proxy) — anyone with network access and the bearer token can view unencrypted SQLite traces and replay prompts using your configured API keys.
