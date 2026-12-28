# llm_inspector

**`llm_inspector` captures, redacts, stores, and replays your Python LLM SDK calls in a local SQLite database with an embedded web dashboard.**

![llm_inspector dashboard walkthrough](docs/images/demo.gif)

*Recorded locally with `python scripts/record_demo.py` against mocked data in `examples/demo.py`.*

---

## 30-Second Quickstart

Install the base package with the provider extra you need (for example `openai`, `anthropic`, `cohere`, `gemini`, `bedrock`, or `all`):

```bash
pip install "llm-inspector[openai]"
```

Add two lines before making LLM calls:

```python
import llm_inspector
llm_inspector.auto()  # starts background SQLite writer & patches installed SDKs

import openai
client = openai.OpenAI()
response = client.chat.completions.create(
    model="<your-model-id>",
    messages=[{"role": "user", "content": "Summarize how SQLite WAL works."}],
)
```

Launch the local dashboard:

```bash
llm-inspector ui
```

Open `http://127.0.0.1:8765` in your browser, or inspect traces from the terminal with `llm-inspector list` and `llm-inspector show --last`.

---

## What You Get

- **Two-line SDK capture**: Non-blocking capture of requests, responses, latency, token counts, estimated cost, tool calls, and exceptions (`status="error"`, `failure_type`, redacted `error_message`).
- **Span nesting**: Group multi-step agent runs using `with llm_inspector.span("name"):` or `@llm_inspector.span("name")`. Propagates automatically across `asyncio` tasks (`asyncio.gather`, `asyncio.create_task`); use `llm_inspector.copy_context()` or `llm_inspector.ContextThreadPoolExecutor` for worker threads.
- **Interactive web dashboard** (`llm-inspector ui`): Flat and tree trace views, relative waterfall timelines, token/cost stats, prompt replay, multi-model side-by-side comparison, diff viewer, budgets & alerts, prompt versioning, datasets, and eval runs.
- **Standalone CLI**: Inspect and manage traces directly (`ui`, `list`, `show`, `clear`, `purge`) with custom `--db PATH` targeting.
- **Process-exit flush**: `atexit` automatically flushes buffered events on normal interpreter exit (or call `llm_inspector.flush()` explicitly).

---

## Dashboard Preview

Run the mocked local demo without API keys to populate the UI immediately:

```bash
python examples/demo.py
llm-inspector ui
```

**Nested Tree & Waterfall Timeline**

![Tree view and waterfall timeline](docs/images/waterfall.png)

**Trace Detail & Tool Calls**

![Trace detail and tool call payload](docs/images/trace-detail.png)

**Side-by-Side Replay Diff**

![Side-by-side response diff](docs/images/replay-diff.png)

---

## Supported Providers

See [docs/SUPPORT_MATRIX.md](docs/SUPPORT_MATRIX.md) for the exact per-provider matrix verified by automated integration and xfail tests.

| Provider / Integration | Sync | Async | Streaming | Errors & Tool Calls | Install Extra |
|---|---|---|---|---|---|
| **OpenAI & OpenAI-compatible** (`deepseek`, `groq`, `mistral`, `perplexity`, `together`, `openrouter`, `fireworks`, `ollama`, `azure_openai`) | Yes | Yes | Yes (content, tokens, TTFT, mid-stream errors) | Errors & tool calls | `openai>=1.26.0` |
| **Anthropic** (`messages.create`) | Yes | Yes | Unsupported | Errors & `tool_use` | `anthropic>=0.30` |
| **Google Gemini** (`Models.generate_content`) | Yes | Unsupported | Unsupported | Errors & `function_call` | `google-genai>=1.4.0` |
| **Cohere** (`ClientV2.chat`) | Yes | Yes | Unsupported | Errors & `tool_calls` | `cohere>=5.8.0` |
| **AWS Bedrock** (`wrap_bedrock(client).converse`) | Yes | Unsupported | Unsupported | Errors (`converse` only; tool blocks not extracted) | `boto3>=1.34.116` |

OpenAI-compatible providers are detected automatically from SDK `base_url` values (no manual tagging needed for capture).

---

## How It Compares

| Capability | `llm_inspector` | Langfuse / LangSmith / Arize Phoenix |
|---|---|---|
| **Primary fit** | Single-developer local debugging & iteration | Production team observability & evaluation platforms |
| **Setup** | `pip install` + 2 lines of Python, single SQLite file | Hosted SaaS account or Docker/Postgres/ClickHouse stack |
| **Infrastructure** | Zero external services; no cloud account required | Managed cloud or self-hosted multi-container infra |
| **Team & org features** | None (single local SQLite DB, optional single bearer token) | RBAC, workspaces, SSO, shared datasets, prompt registries |
| **Production scale** | Bounded `10,000`-event in-memory queue (`put_nowait` drops on overflow) | Distributed ingestion pipelines, long-term retention, alerting SLA |
| **Cost** | MIT-licensed, free locally | Hosted tiers / seat & volume pricing (or ops cost self-hosted) |

Choose `llm_inspector` when you want immediate local trace capture, request/response diffs, and prompt replay without provisioning infrastructure; choose Langfuse, LangSmith, or Phoenix when you need multi-user collaboration, large-scale production telemetry, or managed evaluation pipelines.

See the [FAQ](docs/FAQ.md) for deeper answers on trade-offs, privacy boundaries, redaction limitations, server hosting, and benchmarks.

---

## Configuration

### Database Path

Database path is resolved at call time in strict precedence order:

1. `llm_inspector.configure(db_path="/path/to/traces.db")`
2. CLI `--db PATH` flag on any command (`list`, `show`, `clear`, `purge`, `ui`)
3. `LLM_INSPECTOR_DB_PATH` environment variable
4. Default: `./llm_inspector_data/traces.db`

### Sampling

Capture a fraction of successful calls while keeping errors intact:

```python
import llm_inspector

llm_inspector.configure(
    sample_rate=0.1,        # capture 10% of "ok" calls (default: 1.0)
    error_sample_rate=1.0,  # capture 100% of "error" calls (default: 1.0)
)
llm_inspector.auto()
```

### Redaction

Redaction runs in the caller thread **before** trace events enter the queue:

```python
import llm_inspector

llm_inspector.configure(
    redact_api_keys=True,          # API key prefixes, Bearer/Auth headers, JWTs, sensitive JSON fields
    redact_emails=True,
    redact_phones=False,
    redact_credit_cards=False,
    redact_ssns=False,
    redact_ip_addresses=False,
    custom_redact_patterns=[r"INTERNAL-\d+"],
)
llm_inspector.auto()
```

**Important caveat**: Redaction uses **best-effort regex matching and sensitive JSON field scrubbing** (`api_key`, `headers`, `default_headers`, `extra_headers`). Both **false negatives** (novel secret formats or custom fields) and **false positives** (strings resembling keys, emails, or IPs) are possible. Do not treat it as a formal DLP guarantee.

### Budgets & Alerts

Configure spend thresholds programmatically (or in the dashboard **Budgets** page) for `"global"`, `"provider"`, `"tag"`, or `"user"` scopes over `"day"`, `"week"`, `"month"`, or `"all_time"`:

```python
import llm_inspector

llm_inspector.set_budget(
    scope_type="global",
    threshold=10.0,
    period="day",
    notify_webhook="https://example.com/webhook",  # optional
    notify_slack="https://hooks.slack.com/...",     # optional
)
```

### Async & Thread Span Context

`llm_inspector.span()` uses Python `contextvars`. Spans propagate automatically across `asyncio` tasks (`asyncio.gather`, `asyncio.create_task`), and **do not** propagate automatically across raw threads (`threading.Thread`, `ThreadPoolExecutor.submit`, `loop.run_in_executor`). Wrap callables or use the provided executor:

```python
import llm_inspector

with llm_inspector.span("agent_workflow"):
    with llm_inspector.ContextThreadPoolExecutor(max_workers=4) as pool:
        pool.submit(worker_fn, "task-1")
```

### Provider Keys (Replay, Compare, Evals)

Passive SDK capture inherits credentials from your application's own SDK clients and needs no extra environment variables. Active dashboard features (**Replay**, **Compare**, and **`llm_judge` evaluations**) look up keys via `llm_inspector.configure(...)` or environment variables (`.env` / shell — see [.env.example](.env.example)):

```python
llm_inspector.configure(
    openai_api_key="...",
    anthropic_api_key="...",
    gemini_api_key="...",
    deepseek_api_key="...",
    cohere_api_key="...",
    bedrock_region="us-east-1",
)
```

---

## CLI Reference

```bash
llm-inspector [--db PATH] <command> [options]
```

- `llm-inspector ui [--host HOST] [--port PORT] [--token TOKEN | --generate-token] [--no-browser] [--db PATH]`
  Start the FastAPI dashboard (defaults to `127.0.0.1:8765`). Binding to any non-loopback `--host` without `--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN` exits with status `1`.
- `llm-inspector list [--limit N] [--provider NAME] [--status {ok,error}] [--db PATH]`
  Print a table of recent traces.
- `llm-inspector show [ID | --last] [--db PATH]`
  Inspect full request/response payloads and metadata for one trace (or the latest trace if `ID` is omitted).
- `llm-inspector clear [--status {ok,error}] [--before DAYS] [--yes] [--db PATH]`
  Interactively delete **traces** matching optional status/age filters from the `traces` table (`--yes` skips confirmation). Does **not** touch evals or annotations.
- `llm-inspector purge [--days N] [--dry-run] [--yes] [--db PATH]`
  Apply the retention window (`--days` overrides stored retention setting) and delete old traces **together with related `eval_results` and `annotations` rows**. Supports `--dry-run`.

---

## Performance Overhead

Measured with [benchmarks/overhead.py](benchmarks/overhead.py) on Windows 11 (x64, Python `3.14.7`) against an in-process mocked OpenAI client (`Completions.create`, no network I/O):

| Scenario | Calls | Mean | p50 | p99 |
|---|---|---|---|---|
| Unpatched mocked call | 10,000 | `0.36 µs` | `0.40 µs` | `0.40 µs` |
| Patched call (capture only, default config) | 10,000 | `17.27 µs` (`+16.92 µs`) | `16.10 µs` | `28.10 µs` |
| Patched call on full queue (`put_nowait` drop) | 10,000 | `16.75 µs` | `16.50 µs` | `25.90 µs` |
| Patched + all 6 redaction rules (`1 KB` prompt) | 200 | `116.92 µs` | `111.90 µs` | `251.30 µs` |
| Patched + all 6 redaction rules (`50 KB` prompt) | 200 | `3.47 ms` | `3.42 ms` | `4.24 ms` |
| Patched + all 6 redaction rules (`200 KB` prompt) | 200 | `14.06 ms` | `13.87 ms` | `15.88 ms` |

Redaction runs in the caller thread before enqueue, so caller overhead scales linearly with payload size when redaction patterns are enabled.

---

## Security & Privacy

- **Local capture vs. outbound features**: Trace capture and storage write strictly to your local SQLite database with zero telemetry. However, **Prompt Replay**, **Side-by-Side Compare**, **`llm_judge` evaluations**, and configured **webhook / Slack alerts** intentionally transmit trace content to the provider APIs or webhook endpoints you configure.
- **Dashboard hardening**: `llm-inspector ui` binds to `127.0.0.1` by default, removes wildcard CORS, validates `Host` headers against loopback / `LLM_INSPECTOR_HOST` / `LLM_INSPECTOR_ALLOWED_HOSTS`, enforces `Content-Type: application/json` and same-origin checks on mutating requests, sets CSP/anti-framing headers, and requires bearer/cookie auth when bound to non-loopback hosts. Place behind TLS on untrusted networks.
- **Storage permissions**: On POSIX systems, `llm_inspector_data/` is created with mode `0700` and SQLite database/WAL files with mode `0600`. On Windows, host OS user ACLs apply.

See [SECURITY.md](SECURITY.md) for the full threat model and vulnerability reporting instructions.

---

## Known Limitations

- **Unsupported SDK paths** (verified in [docs/SUPPORT_MATRIX.md](docs/SUPPORT_MATRIX.md) and [tests/test_streaming_support_matrix.py](tests/test_streaming_support_matrix.py)):
  - **OpenAI**: `responses.create` is not patched (only `chat.completions.create` sync/async/streaming is captured).
  - **Anthropic**: `messages.create(stream=True)` logs before stream iteration (empty response/tokens) and `messages.stream()` is unpatched.
  - **Google Gemini**: `models.generate_content_stream` (streaming) and `client.aio.models.generate_content` (async) are unpatched.
  - **Cohere**: `chat_stream` (sync & async) is unpatched.
  - **AWS Bedrock**: `wrap_bedrock(client)` only wraps synchronous `converse`; `converse_stream`, `invoke_model`, and `aioboto3` are unsupported, and tool-use blocks are not extracted.
- **Unencrypted SQLite at rest**: `traces.db` is stored as a standard unencrypted SQLite database.
- **Webhooks near exit**: Budget and anomaly webhook POSTs run asynchronously in daemon threads (`timeout=5`) and may be lost if the process exits before delivery completes.
- **Signals bypass `atexit`**: Terminating a process with `SIGTERM` or `SIGKILL` skips Python's `atexit` flush hook; call `llm_inspector.flush()` before shutdown in managed workers.
- **Queue overflow drops events**: The in-memory queue is bounded at `10,000` events and drops overflowing events immediately via `put_nowait` (warnings are rate-limited to once per 60s). Check counts via `llm_inspector.stats()`.
- **Raw threads**: Span context does not propagate across `threading.Thread` or standard `ThreadPoolExecutor` unless wrapped with `llm_inspector.copy_context()` or `llm_inspector.ContextThreadPoolExecutor`.

---

## Architecture Pipeline

1. **Caller thread**: SDK patch wrapper extracts request/response or error metadata → runs `redact_event()` once before queueing → pushes to the bounded queue (`put_nowait`).
2. **Background daemon worker**: Batches up to 20 events (or flushes every 1.0s) into SQLite WAL mode, then runs throttled anomaly/retention checks (`>= 60s` interval) and spawns daemon threads for budget/anomaly webhooks.
3. **Process exit**: Registered `atexit` hook (`flush_worker`) drains remaining queued events synchronously.

---

## Contributing & Development

Run the test suite from a checkout (with `@pytest.mark.live` skipped by default unless `-m live` is passed):

```bash
pip install -e ".[dev,all]"
pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on pull requests, issue reports, and running checks.

---

## License

MIT — see [LICENSE](LICENSE).
