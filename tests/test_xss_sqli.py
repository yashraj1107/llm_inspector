"""Tests for XSS escaping, CSP/security headers, and SQL injection resistance (Task 4)."""

import json
import re
import subprocess
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from llm_inspector import server, storage


def test_security_headers_present_on_ui_and_api(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "headers.db")
    client = TestClient(server.app, base_url="http://localhost:8765")

    for path in ("/", "/api/stats/cost"):
        resp = client.get(path)
        assert resp.status_code == 200
        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp
        assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "no-referrer"


def test_no_inline_event_handlers_in_static_assets():
    static_dir = Path(__file__).resolve().parent.parent / "llm_inspector" / "static"
    pattern = re.compile(r"\bon(?:click|change|mouseover|mouseout|error|load)\s*=", re.IGNORECASE)
    for file_path in list(static_dir.glob("*.js")) + list(static_dir.glob("*.html")):
        content = file_path.read_text(encoding="utf-8")
        matches = pattern.findall(content)
        assert not matches, f"Found inline event handler {matches} in {file_path.name}"


def test_sql_injection_in_search_and_filters(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "sqli.db"
    monkeypatch.setattr(storage, "_DB_PATH", db_file)

    conn = storage.get_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO traces (
                    id, timestamp, provider, model, request_json, response_json,
                    latency_ms, prompt_tokens, completion_tokens, status, tags
                ) VALUES (?, ?, ?, ?, ?, ?, 100, 10, 5, 'ok', 'safe-tag')
                """,
                (
                    str(uuid.uuid4()),
                    int(time.time()),
                    "openai",
                    "gpt-4o",
                    json.dumps({"messages": [{"role": "user", "content": "hello world"}]}),
                    json.dumps({"content": "hi there"}),
                ),
            )
    finally:
        conn.close()

    client = TestClient(server.app, base_url="http://localhost:8765")

    sqli_payloads = [
        "' OR '1'='1",
        "'; DROP TABLE traces; --",
        "' UNION SELECT id, id, id, id, id, id, id, id, id, id, id, id, id, id FROM traces --",
        "\") OR 1=1 --",
    ]
    for payload in sqli_payloads:
        assert client.get("/api/traces", params={"search": payload}).json() == []
        assert client.get("/api/traces", params={"provider": payload}).json() == []
        assert client.get("/api/traces", params={"status": payload}).json() == []
        assert client.get("/api/traces", params={"root_trace_id": payload}).json() == []

    # Verify table was not dropped and normal search still returns the row
    rows = client.get("/api/traces", params={"search": "hello world"}).json()
    assert len(rows) == 1
    assert rows[0]["model"] == "gpt-4o"


def test_frontend_jsdom_escapes_xss_payloads(tmp_path: Path):
    repo_root = Path(__file__).resolve().parent.parent
    node_modules = repo_root / "node_modules" / "jsdom"
    assert node_modules.exists(), "jsdom must be installed in node_modules for frontend XSS test"

    script = tmp_path / "xss_check.js"
    script.write_text(
        f"""
const fs = require('fs');
const path = require('path');
const {{ JSDOM }} = require({json.dumps(str(node_modules))});

const staticDir = {json.dumps(str(repo_root / "llm_inspector" / "static"))};
let html = fs.readFileSync(path.join(staticDir, 'index.html'), 'utf-8');
html = html.replace(/<script\\s+src="\\/static\\/([^"]+)"><\\/script>/g, (_, f) => {{
  const code = fs.readFileSync(path.join(staticDir, f), 'utf-8');
  return '<script>' + code + '</script>';
}});

const xssModel = '<img src=x onerror="window.__xss=1">';
const xssTag = '<script>window.__xss=2<\\/script>';
const xssErr = '<img src=x onerror="window.__xss=3">';
const xssPrompt = '<script>window.__xss=4<\\/script><img src=x onerror="window.__xss=5">';
const xssResp = '<img src=x onerror="window.__xss=6">';
const xssUser = '<script>window.__xss=7<\\/script>';

const traceSummary = {{
  id: 'trace-xss-1',
  provider: 'openai" onmouseover="window.__xss=8',
  model: xssModel,
  status: 'error',
  failure_type: '<img src=x onerror="window.__xss=9">',
  latency_ms: 150,
  timestamp: new Date().toISOString(),
  prompt_tokens: 10,
  completion_tokens: 5,
  error_message: xssErr,
  pinned: 0,
  tags: xssTag,
  user_id: xssUser,
  parent_trace_id: null,
  root_trace_id: 'trace-xss-1',
  span_type: 'llm_call',
}};

const traceDetail = {{
  ...traceSummary,
  request_json: {{ messages: [{{ role: 'user', content: xssPrompt }}] }},
  response_json: {{ content: xssResp }},
  annotation: {{ rating: 1, note: '<img src=x onerror="window.__xss=10">' }},
}};

const dom = new JSDOM(html, {{
  url: 'http://localhost:8765/',
  runScripts: 'dangerously',
  beforeParse(window) {{
    window.__xss = undefined;
    window.fetch = async (url) => {{
      const u = String(url);
      if (u.includes('/api/stats/cost')) return {{ ok: true, json: async () => ({{ today: 0, week: 0, all: 0 }}) }};
      if (u.includes('/api/providers/available')) return {{ ok: true, json: async () => [{{ provider: 'openai', available: true }}] }};
      if (u.includes('/api/traces/trace-xss-1/history')) return {{ ok: true, json: async () => [traceDetail, {{ ...traceDetail, id: 'trace-xss-2' }}] }};
      if (u.includes('/api/traces/trace-xss-1')) return {{ ok: true, json: async () => traceDetail }};
      if (u.includes('/api/traces')) return {{ ok: true, json: async () => [traceSummary] }};
      if (u.includes('/api/pricing/stale')) return {{ ok: true, json: async () => [] }};
      if (u.includes('/api/budgets')) return {{ ok: true, json: async () => [] }};
      if (u.includes('/api/alerts')) return {{ ok: true, json: async () => [] }};
      return {{ ok: true, json: async () => ({{}}) }};
    }};
  }},
}});

setTimeout(async () => {{
  try {{
    // Trigger trace selection and DIFF rendering
    await dom.window.selectTrace('trace-xss-1');
    const diffHtml = dom.window.renderTwoColumnDiff(xssPrompt, xssResp, false, true);
    if (diffHtml.includes('<script>') || diffHtml.includes('<img ')) {{
      throw new Error('Unescaped HTML in renderTwoColumnDiff: ' + diffHtml);
    }}
    if (dom.window.document.querySelectorAll('img').length > 0) {{
      throw new Error('Injected <img> tag found in DOM!');
    }}
    const injectedScripts = dom.window.document.querySelectorAll('#filter-sidebar script, #trace-list script, #detail-panel script');
    if (injectedScripts.length > 0) {{
      throw new Error('Injected <script> tag found in DOM!');
    }}
    if (dom.window.__xss !== undefined) {{
      throw new Error('XSS payload executed: ' + dom.window.__xss);
    }}
    const modelEl = dom.window.document.querySelector('#filter-model .filter-text-mono');
    if (!modelEl || !modelEl.innerHTML.includes('&lt;img')) {{
      throw new Error('Expected escaped model text in sidebar, got: ' + (modelEl ? modelEl.innerHTML : 'null'));
    }}
    process.exit(0);
  }} catch (err) {{
    console.error(err);
    process.exit(1);
  }}
}}, 350);
""",
        encoding="utf-8",
    )

    proc = subprocess.run(
        ["node", str(script)],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
