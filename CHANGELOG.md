# Changelog

All notable changes to `llm_inspector` will be documented in this file.

## [0.4.1] - 2026-12-06

### Fixed
- **Failed SDK Call Capture**: Wrapped all patched SDK calls (`openai`, `anthropic`, `gemini`, `cohere`, and `wrap_bedrock`)—including sync, async, and OpenAI sync/async stream iterators—in `try/except` so failed calls record `status="error"`, `failure_type`, `latency_ms`, redacted `error_message`, request payload, and active span linkage before re-raising the original exception unchanged.
- **Process Exit Trace Loss**: Added `flush_worker(timeout=3.0)` with idempotent `atexit` registration in `start_worker()`, and exported `llm_inspector.flush(timeout=3.0)` so short-lived scripts flush queued traces cleanly on exit without hanging if the worker was never started or the DB is unavailable.
- **SQLite Concurrency & Startup Overhead**: Moved schema creation, `PRAGMA user_version`-tracked migrations, seeding, and WAL initialization in `storage.get_connection()` to a lock-guarded one-time init keyed by resolved DB path; configured `timeout=30.0`, `PRAGMA busy_timeout=30000`, `PRAGMA synchronous=NORMAL`, and added indexes on `traces(timestamp)`, `traces(root_trace_id)`, `traces(parent_trace_id)`, and `traces(status, timestamp)`.
- **Worker Blocking on Webhooks & Per-Batch Checks**: Offloaded budget and anomaly webhook/Slack POSTs to background daemon threads (preserving `timeout=5` and logging failures to `stderr`), and throttled `run_anomaly_checks()` and `run_retention_check()` in `queue_worker._flush()` to at most once every 60 seconds.
- **Cost Stats Memory & Query Efficiency**: Replaced the full-table scan in `GET /api/stats/cost` with SQL `GROUP BY model` conditional aggregation.
- **Configurable Database Path & Precedence**: Added `LLM_INSPECTOR_DB_PATH` env var, `--db PATH` on all CLI commands (`list`, `show`, `clear`, `purge`, `ui`), and `llm_inspector.configure(db_path=...)` resolved at call time with precedence `configure() > --db > env var > default`; updated the background worker to switch connections dynamically and added `queue_worker.reset_worker()`.
- **Deprecated `utcnow()` / `utcfromtimestamp()` Removal**: Added `llm_inspector._time.utcnow_naive()` and `utcfromtimestamp_naive()` returning naive UTC datetimes matching existing ISO timestamps, eliminating all `DeprecationWarning` calls in `llm_inspector`.

### Added
- Shared patch capture/error-recording module `llm_inspector/patches/common.py`.
- Error-message redaction support in `llm_inspector/redaction.py` (`redact_event`).
- Thread context-propagation helpers `llm_inspector.copy_context()` and `llm_inspector.ContextThreadPoolExecutor` for `ThreadPoolExecutor`, `loop.run_in_executor`, and `threading.Thread`.
- Packaging extras (`dev`, `cohere>=5.8.0`, `bedrock>=1.34.116`, updated `all`), pytest configuration (`testpaths`, `live` marker, `asyncio_mode`), and GitHub Actions CI matrix (`.github/workflows/ci.yml`).
- Provider capability documentation in `docs/SUPPORT_MATRIX.md` (linked from `README.md`) and caller-side overhead benchmark in `benchmarks/overhead.py`.
- Automated tests: `tests/conftest.py` (per-test DB/worker isolation), `tests/test_error_capture.py`, `tests/test_flush_on_exit.py`, `tests/test_storage_hardening.py`, `tests/test_worker_unblocked.py`, `tests/test_cost_stats.py`, `tests/test_redaction_hardened.py`, `tests/test_dashboard_hardening.py`, `tests/test_nonlocal_auth.py`, `tests/test_xss_sqli.py`, `tests/test_posix_permissions.py`, `tests/test_db_path_config.py`, `tests/test_real_sdk_integration.py`, `tests/test_context_propagation.py`, `tests/test_streaming_support_matrix.py`, and `tests/test_time_migration.py`.
- Security policy and threat model documentation in `SECURITY.md` and `README.md`.

### Security
- **Cost Stats Key & DB Re-Initialization Carryover**: Fixed `fetchCostStats()` in `llm_inspector/static/app.js` to read `stats.all` matching `GET /api/stats/cost`, and updated `storage.get_connection()` to re-initialize if `traces.db` is missing while its resolved path is cached in `_initialized_paths`.
- **Hardened Secret Redaction**: Expanded `BUILTIN_PATTERNS["api_key"]` in `llm_inspector/redaction.py` to match `sk-`, `sk-proj-`, `sk-ant-`, `sk-or-`, `AIza...`, `gsk_`, `xai-`, `ghp_`, `gho_`, `github_pat_`, AWS `AKIA`/`ASIA`, Slack `xox[baprs]-`, `Bearer <token>`, `Authorization: ...` headers, and JWTs; scrubbed `api_key` and sensitive header fields inside serialized `request_json` (`headers`, `default_headers`, `extra_headers`); and ensured `redact_event()` runs in the caller thread before events enter the ingestion queue.
- **Dashboard Hardening (CORS, Host & CSRF)**: Removed implicit cross-origin access (same-origin only), added `Host` allowlist validation (loopback hosts plus `LLM_INSPECTOR_HOST` / `LLM_INSPECTOR_ALLOWED_HOSTS`, rejecting others with `403` and ignoring `*`), enforced same-origin `Origin` checks (`403`) and `Content-Type: application/json` (`415`) on all `POST`/`PUT`/`PATCH`/`DELETE` routes.
- **Non-Loopback Bind Authentication**: Added `--host` (default `127.0.0.1`), `--token`, and `--generate-token` to `llm-inspector ui`. Non-loopback binds refuse to start without a token, warn on stderr, and protect dashboard routes/API/static assets via `Authorization: Bearer` headers, `/auth/login`, or `?token=` login exchanging into an `HttpOnly`, `SameSite=Strict` session cookie.
- **XSS, SQLi Audit & Security Headers**: Escaped untrusted DOM interpolations, replaced inline JS `on*=` handlers with `addEventListener` bindings across `llm_inspector/static/`, and added `Content-Security-Policy` (`script-src 'self'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer` headers on all HTTP responses. Verified SQL endpoints remain parameterized.
- **POSIX Storage Permissions**: Restricted `llm_inspector_data/` to `0700` and `traces.db` (plus `-wal`/`-shm` sidecars) to `0600` on POSIX platforms, skipping silently on Windows.

## [0.4.0] - 2026-11-17

### Added
- PII/secret redaction, probabilistic capture sampling, retention/purging, statistical anomaly detection, budgets/alerting, cost attribution, golden datasets, evaluations/regressions, annotations, prompt versioning, AWS Bedrock & Cohere support.
