# Changelog

All notable changes to `llm_inspector` will be documented in this file.

## [0.5.0] - 2026-12-06

### Highlights
- **Failed SDK Call Capture**: All patched SDK entry points (`openai`, `anthropic`, `gemini`, `cohere`, and `wrap_bedrock`)—including sync, async, and OpenAI sync/async stream iterators—now record `status="error"`, `failure_type`, `latency_ms`, redacted `error_message`, request payload, and active span linkage before re-raising the original exception unchanged.
- **Reliable Exit Flush & Telemetry**: Added `flush_worker(timeout=3.0)` with idempotent `atexit` registration in `start_worker()`, exported `llm_inspector.flush(timeout=3.0)` and `llm_inspector.stats()` (`queued`, `dropped`, `written`), plus `llm_inspector.copy_context()` and `llm_inspector.ContextThreadPoolExecutor` for thread-safe span propagation.
- **Configurable DB Path**: Added `LLM_INSPECTOR_DB_PATH`, `--db PATH` on all CLI commands (`list`, `show`, `clear`, `purge`, `ui`), and `llm_inspector.configure(db_path=...)` resolved at call time (`configure() > --db > env var > default`).
- **Docs, Demo & CI Hardening**: Added [docs/SUPPORT_MATRIX.md](docs/SUPPORT_MATRIX.md), caller-side overhead benchmark ([benchmarks/overhead.py](benchmarks/overhead.py)), mocked no-API-key demo ([examples/demo.py](examples/demo.py)), [SECURITY.md](SECURITY.md), [CONTRIBUTING.md](CONTRIBUTING.md), [RELEASING.md](RELEASING.md), GitHub CI/release workflows, and validation scripts (`scripts/check_dist.py`, `scripts/check_docs.py`, `scripts/smoke_test.py`). Single-sourced `__version__` via `llm_inspector.__version__`.

### Security
- **Hardened Single-Pass Pre-Queue Redaction**: Expanded `BUILTIN_PATTERNS["api_key"]` (`sk-`, `sk-proj-`, `sk-ant-`, `sk-or-`, `AIza`, `gsk_`, `xai-`, `ghp_`, `gho_`, `github_pat_`, AWS `AKIA`/`ASIA`, Slack `xox*`, `Bearer`, `Authorization:`, JWTs), scrubbed `api_key` and sensitive headers (`headers`, `default_headers`, `extra_headers`) inside `request_json`, sped up large-payload regex scanning with precompiled/cached patterns, and ensured `redact_event()` runs once in the caller thread before queueing (skipping duplicate passes in `enqueue_event` for already-redacted SDK events while preserving redaction for manual/injected events).
- **Dashboard Hardening & Security Headers**: Removed wildcard CORS (same-origin only), validated `Host` headers against loopback / `LLM_INSPECTOR_HOST` / `LLM_INSPECTOR_ALLOWED_HOSTS` (`*` ignored), required `Content-Type: application/json` and same-origin `Origin` on mutating endpoints, escaped untrusted DOM interpolations, replaced inline JS `on*=` handlers with `addEventListener`, removed external Google Fonts `@import` violating CSP, and set `Content-Security-Policy` (`script-src 'self'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
- **Non-Loopback Auth & POSIX Permissions**: Required `--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN` for non-loopback `llm-inspector ui` binds, and restricted `llm_inspector_data/` (`0700`) and SQLite DB/WAL/SHM files (`0600`) on POSIX systems.

### Fixes
- **Dashboard Tree View Child Spans**: Fixed a pre-existing `v0.4.0` bug where `applyFilters()` in `llm_inspector/static/app.js` filtered out child spans even in `View: Tree` mode and `#btn-view-toggle` in `llm_inspector/static/trace-list.js` bypassed `applyFilters()`.
- **UI Banners & Console Cleanliness**: Fixed duplicate inline `display:flex` overriding hidden alert banners in `index.html`, added an inline empty favicon to eliminate browser 404 console noise, and fixed `fetchCostStats()` in `app.js` to read `stats.all`.
- **SQLite Concurrency & Missing DB Re-init**: Keyed one-time schema/WAL/index initialization in `storage.get_connection()` by resolved DB path with lock synchronization (re-initializing automatically if the file is deleted), configured `timeout=30.0`, `PRAGMA busy_timeout=30000`, `PRAGMA synchronous=NORMAL`, and added indexes on `traces(timestamp)`, `root_trace_id`, `parent_trace_id`, and `(status, timestamp)`.
- **Worker Non-Blocking & Throttling**: Replaced full-table cost scan with SQL `GROUP BY model`, offloaded budget/anomaly webhook POSTs to daemon threads (`timeout=5`), and throttled `run_anomaly_checks()` and `run_retention_check()` to at most once per 60 seconds.
- **Eval LLM Error Visibility**: `evals.run_eval()` and `GET /api/evals/{eval_run_id}` now report `errors` and `first_error` (shown in the dashboard eval results panel) instead of masking failed LLM calls behind `pass_rate=0.0`.
- **Python 3.14 `utcnow()` Removal**: Replaced deprecated internal `datetime.utcnow()` / `datetime.utcfromtimestamp()` calls via `llm_inspector._time`.
- **Verified Provider Lower Bounds**: Raised extras to verified tested minimums (`openai>=1.26.0`, `google-genai>=1.4.0`) alongside `anthropic>=0.30`, `cohere>=5.8.0`, and `boto3>=1.34.116`.

### Behavior changes (Upgrading from 0.4.0)
- **Scripts/curl hitting dashboard APIs**: All `POST`, `PUT`, `PATCH`, and `DELETE` requests now require `-H "Content-Type: application/json"` (`415` otherwise, including empty bodies) and reject cross-origin `Origin` headers (`403`). Requests with non-loopback `Host` headers return `403` unless allowed via `LLM_INSPECTOR_HOST` / `LLM_INSPECTOR_ALLOWED_HOSTS`.
- **Non-loopback UI binding requires auth**: `llm-inspector ui` defaults `--host` to `127.0.0.1` and now exits with code `1` on non-loopback hosts (e.g. `0.0.0.0`) unless `--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN` is supplied.
- **Queue saturation drops instead of blocking**: `enqueue_event()` now uses non-blocking `put_nowait` and drops overflowing events when the `10,000`-event buffer fills instead of blocking up to `0.1s` (rate-limited stderr warning once per 60s; counters via `llm_inspector.stats()`).
- **Dynamic DB path resolution**: `db_path()` resolves at call time (`configure(db_path=...) > --db > LLM_INSPECTOR_DB_PATH > llm_inspector_data/traces.db`) rather than relying on an import-time constant.

### Known limitations
- **Unsupported SDK paths** (see [docs/SUPPORT_MATRIX.md](docs/SUPPORT_MATRIX.md)): OpenAI `responses.create`; Anthropic streaming (`messages.create(stream=True)` and `messages.stream()`); Google Gemini streaming (`generate_content_stream`) and async (`client.aio.models.generate_content`); Cohere `chat_stream`; AWS Bedrock `converse_stream`, `invoke_model`, `aioboto3`, and Bedrock tool-use extraction.
- **Unencrypted SQLite at rest**: Captured traces are persisted in an unencrypted SQLite file (`traces.db`).
- **Best-effort regex redaction**: False negatives (novel token formats, arbitrary text) and false positives are possible; not a formal DLP guarantee.
- **Webhooks & signals near exit**: Daemon-thread webhook POSTs queued right before exit may not complete, and `SIGTERM` / `SIGKILL` bypass Python's `atexit` flush hook (call `llm_inspector.flush()` explicitly before shutdown).
- **Bounded queue & raw threads**: Queue overflow drops events (`llm_inspector.stats()`), and `span()` does not cross raw `threading.Thread` / `ThreadPoolExecutor` boundaries without `llm_inspector.copy_context()` or `llm_inspector.ContextThreadPoolExecutor`.

## [0.4.0] - 2026-11-17

### Added
- PII/secret redaction, probabilistic capture sampling, retention/purging, statistical anomaly detection, budgets/alerting, cost attribution, golden datasets, evaluations/regressions, annotations, prompt versioning, AWS Bedrock & Cohere support.
