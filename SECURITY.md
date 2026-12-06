# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in `llm_inspector`, please **do not** open a public GitHub issue with exploit details.

Instead, report it privately via **GitHub Security Advisories** ("Report a vulnerability" under the repository's **Security** tab) or contact the repository maintainers directly. Please include:

- A description of the vulnerability and its potential impact.
- Steps to reproduce or a minimal proof of concept.
- The `llm_inspector` version, Python version, and operating system.

We will acknowledge receipt and work on a fix before public disclosure.

---

## Threat Model & Security Boundaries

`llm_inspector` is designed as a **local-first developer observability tool**. Understanding its trust boundaries helps you deploy it safely:

### 1. Local Trace Storage
- Captured prompts, completions, tool calls, error messages, and metadata are persisted to `./llm_inspector_data/traces.db` (SQLite).
- On POSIX systems (Linux/macOS), `llm_inspector` restricts the data directory to mode `0700` and the SQLite database (and `-wal`/`-shm` sidecars) to mode `0600`. On Windows, POSIX chmod is skipped and access relies on host OS user ACLs.
- SQLite files on disk are **not encrypted**. Treat `llm_inspector_data/traces.db` with the same sensitivity as application logs or `.env` files.

### 2. Dashboard Binding, CSRF, and Authentication
- By default, `llm-inspector ui` binds strictly to `127.0.0.1:8765` (loopback only) and trusts only local requests.
- To defend against cross-site request forgery (CSRF) and DNS rebinding from untrusted browser tabs:
  - No wildcard CORS headers are emitted (same-origin by default).
  - `Host` headers are validated against loopback hosts (`localhost`, `127.0.0.1`, `::1`), the bound `--host`, and `LLM_INSPECTOR_ALLOWED_HOSTS`.
  - State-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) require `Content-Type: application/json` and reject cross-origin `Origin` headers.
  - Responses include `Content-Security-Policy` (`script-src 'self'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: no-referrer`.
- Binding to a non-loopback address (`--host 0.0.0.0` or LAN/VPN IP) **requires** authentication via `--token`, `--generate-token`, or `LLM_INSPECTOR_TOKEN`. Always terminate TLS in front of the server (e.g., SSH tunnel, Tailscale, or HTTPS reverse proxy) if exposing the dashboard over a network.

### 3. Redaction Scope (Best-Effort Only)
- Secret and PII redaction runs in the caller thread **before** trace events enter the in-memory queue, scrubbing known API key patterns, bearer/auth headers, JWTs, and sensitive JSON fields (`api_key`, `headers`, `default_headers`, `extra_headers`).
- Regex- and field-based redaction is **best-effort defense-in-depth, not a formal DLP or compliance guarantee**. Novel token formats, custom headers, or arbitrary sensitive prompt content may still be written to `traces.db`.

### 4. Outbound Requests (Replay, Evaluations & Webhooks)
- **Passive trace capture** records calls your application already makes and sends **no telemetry** off your machine.
- **Active dashboard features** — specifically **Prompt Replay**, **Side-by-Side Compare**, **`llm_judge` evaluations**, and configured **Budget / Anomaly Webhook or Slack alerts** — intentionally make outbound HTTP requests using your configured provider API keys and webhook URLs. Never expose an unauthenticated dashboard instance where untrusted users could replay prompts or inspect captured traces.
