# Changelog

All notable changes to `llm_inspector` will be documented in this file.

## [0.4.1] - 2026-12-06

### Upgrading from 0.4.0
- **Scripts/curl hitting dashboard APIs**: All `POST`, `PUT`, `PATCH`, and `DELETE` requests now require `-H "Content-Type: application/json"` (returns `415` otherwise, even with empty bodies), and cross-origin `Origin` headers return `403`. Requests with a non-loopback `Host` header are rejected (`403`) unless listed in `LLM_INSPECTOR_ALLOWED_HOSTS` or `LLM_INSPECTOR_HOST`.
- **Non-loopback UI binding requires auth**: `llm-inspector ui` defaults `--host` to `127.0.0.1` and now exits with code `1` if you pass a non-loopback `--host` (such as `0.0.0.0`) without `--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN`.
- **Queue saturation drops instead of blocking**: `enqueue_event()` now uses non-blocking `put_nowait` and drops events when the `10,000`-event buffer fills instead of blocking up to `0.1s` (check counts with `llm_inspector.stats()`).
- **Dynamic DB path resolution**: Database paths resolve dynamically at call time (`configure(db_path=...) > --db > LLM_INSPECTOR_DB_PATH > llm_inspector_data/traces.db`) instead of caching an import-time constant.

### Breaking & Behavior Changes (Dashboard / Curl / CI)
- **Host Header & CORS Hardening**: Wildcard/permissive CORS is removed (same-origin only). HTTP requests with a `Host` header outside `{localhost, 127.0.0.1, ::1}` (plus non-wildcard `LLM_INSPECTOR_HOST` and `LLM_INSPECTOR_ALLOWED_HOSTS`; `*` is ignored) are rejected with `403`.
- **CSRF & Content-Type Enforcement**: All `POST`, `PUT`, `PATCH`, and `DELETE` endpoints require `Content-Type: application/json` (`415` otherwise, including bodyless requests via `curl`) and reject cross-origin `Origin` headers with `403`.
- **Non-Loopback Auth Required**: `llm-inspector ui` defaults `--host` to `127.0.0.1` and **refuses to start** (exit code `1`) on non-loopback addresses unless `--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN` is provided.
- **Non-Blocking Queue Drop on Saturation**: `enqueue_event()` no longer blocks up to `0.1s` when the 10,000-event queue is full; it uses `put_nowait`, drops overflowing events cleanly, tracks `dropped` via `llm_inspector.stats()`, and rate-limits stderr warnings to at most once every 60 seconds.

### Fixed
- **Failed SDK Call Capture**: Wrapped all patched SDK calls (`openai`, `anthropic`, `gemini`, `cohere`, and `wrap_bedrock`)—including sync, async, and OpenAI sync/async stream iterators—so failed calls record `status="error"`, `failure_type`, `latency_ms`, redacted `error_message`, request payload, and active span linkage before re-raising the original exception unchanged.
- **Process Exit Trace Loss**: Added `flush_worker(timeout=3.0)` with idempotent `atexit` registration in `start_worker()`, and exported `llm_inspector.flush(timeout=3.0)` so short-lived scripts flush queued traces cleanly on exit.
- **SQLite Concurrency & Startup Overhead**: Keyed one-time schema/WAL/index initialization in `storage.get_connection()` by resolved DB path with lock synchronization (re-initializing automatically if deleted), configured `timeout=30.0`, `PRAGMA busy_timeout=30000`, `PRAGMA synchronous=NORMAL`, and added indexes on `traces(timestamp)`, `traces(root_trace_id)`, `traces(parent_trace_id)`, and `traces(status, timestamp)`.
- **Worker Blocking on Webhooks & Per-Batch Checks**: Offloaded budget and anomaly webhook/Slack POSTs to background threads (`timeout=5`, logging errors to stderr) and throttled `run_anomaly_checks()` and `run_retention_check()` to at most once per 60 seconds.
- **Cost Stats Query & UI Key**: Replaced full-table Python scan in `GET /api/stats/cost` with SQL `GROUP BY model` conditional aggregation, and fixed `fetchCostStats()` in `llm_inspector/static/app.js` to read `stats.all`.
- **Dashboard Tree View Child Spans & UI Fixes**: Fixed a pre-existing `0.4.0` bug where `applyFilters()` in `llm_inspector/static/app.js` filtered out child spans even in `View: Tree` mode and `#btn-view-toggle` in `llm_inspector/static/trace-list.js` bypassed filter re-evaluation. Also fixed duplicate inline `display:flex` overriding hidden alert banners in `index.html`, removed external Google Fonts `@import` blocked by CSP in `style.css`, and added an inline empty favicon to prevent browser 404 console errors.
- **Eval LLM Error Visibility**: `evals.run_eval()` and `GET /api/evals/{eval_run_id}` now expose `errors` and `first_error` (surfaced in the dashboard eval results summary) so failed LLM calls are not masked by `pass_rate=0.0`.
- **Configurable DB Path**: Added `LLM_INSPECTOR_DB_PATH` env var, `--db PATH` on all CLI commands (`list`, `show`, `clear`, `purge`, `ui`), and `llm_inspector.configure(db_path=...)` resolved at call time (`configure() > --db > env var > default`).
- **Python 3.14 `utcnow()` Deprecation Removal**: Migrated all internal `datetime.utcnow()` and `datetime.utcfromtimestamp()` calls to `llm_inspector._time.utcnow_naive()` / `utcfromtimestamp_naive()`, maintaining identical naive ISO strings in SQLite.

### Security
- **Hardened Single-Pass Pre-Queue Redaction**: Expanded `BUILTIN_PATTERNS["api_key"]` (`sk-`, `sk-proj-`, `sk-ant-`, `sk-or-`, `AIza`, `gsk_`, `xai-`, `ghp_`, `gho_`, `github_pat_`, AWS `AKIA`/`ASIA`, Slack `xox*`, `Bearer`, `Authorization:`, JWTs), scrubbed `api_key` and sensitive header dicts inside `request_json`, sped up large-payload regex matching, and ensured `redact_event()` runs once in the caller thread before queueing (skipping duplicate redaction in `enqueue_event` for already-redacted SDK events).
- **XSS, SQLi Audit & Security Headers**: Escaped untrusted DOM interpolations, replaced inline JS `on*=` handlers with `addEventListener` bindings, and added `Content-Security-Policy` (`script-src 'self'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
- **POSIX Storage Permissions**: Restricted `llm_inspector_data/` to `0700` and `traces.db` (plus `-wal`/`-shm` sidecars) to `0600` on POSIX platforms.

### Added
- `llm_inspector.stats()` queue telemetry (`queued`, `dropped`, `written`), `llm_inspector.copy_context()`, and `llm_inspector.ContextThreadPoolExecutor`.
- Single-sourced package version via `llm_inspector.__version__` (`pyproject.toml` dynamic version + `server.py`).
- Provider capabilities documentation in `docs/SUPPORT_MATRIX.md` (with verified minimums `openai>=1.26.0`, `anthropic>=0.30`, `cohere>=5.8.0`, `google-genai>=1.4.0`, `boto3>=1.34.116`), caller-side benchmark in `benchmarks/overhead.py`, `SECURITY.md`, `CONTRIBUTING.md`, `RELEASING.md`, `.env.example`, GitHub CI/release workflows, and validation scripts (`scripts/check_dist.py`, `scripts/check_docs.py`, `scripts/smoke_test.py`).
- Comprehensive pytest suite with per-test temp DB isolation (`tests/conftest.py`), `@pytest.mark.live` gating, real-SDK HTTP/Stubber integration tests, and streaming xfail tests.

## [0.4.0] - 2026-11-17

### Added
- PII/secret redaction, probabilistic capture sampling, retention/purging, statistical anomaly detection, budgets/alerting, cost attribution, golden datasets, evaluations/regressions, annotations, prompt versioning, AWS Bedrock & Cohere support.
