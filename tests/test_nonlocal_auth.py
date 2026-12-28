"""Tests for CLI --host/--token/--generate-token and server auth middleware (Task 3)."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from llm_inspector import cli, server, storage


@pytest.fixture(autouse=True)
def clean_auth_env():
    old_token = os.environ.pop("LLM_INSPECTOR_TOKEN", None)
    old_host = os.environ.pop("LLM_INSPECTOR_HOST", None)
    yield
    os.environ.pop("LLM_INSPECTOR_TOKEN", None)
    os.environ.pop("LLM_INSPECTOR_HOST", None)
    if old_token is not None:
        os.environ["LLM_INSPECTOR_TOKEN"] = old_token
    if old_host is not None:
        os.environ["LLM_INSPECTOR_HOST"] = old_host


def test_cli_refuses_nonlocal_bind_without_token(monkeypatch, capsys):
    monkeypatch.delenv("LLM_INSPECTOR_TOKEN", raising=False)
    monkeypatch.setitem(sys.modules, "uvicorn", mock.MagicMock())

    args = SimpleNamespace(
        host="0.0.0.0",
        port=8765,
        token=None,
        generate_token=False,
        no_browser=True,
    )
    with pytest.raises(SystemExit) as exc_info:
        cli.cmd_ui(args)

    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "Refusing to bind to non-loopback host" in captured.err


def test_cli_nonlocal_bind_with_generate_token_prints_warning_and_token(monkeypatch, capsys):
    monkeypatch.delenv("LLM_INSPECTOR_TOKEN", raising=False)
    monkeypatch.delenv("LLM_INSPECTOR_HOST", raising=False)

    fake_uvicorn = mock.MagicMock()
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setattr(cli.secrets, "token_urlsafe", lambda n: "generated-test-token-32bytes")

    args = SimpleNamespace(
        host="0.0.0.0",
        port=8765,
        token=None,
        generate_token=True,
        no_browser=True,
    )
    cli.cmd_ui(args)

    captured = capsys.readouterr()
    assert "WARNING: Binding dashboard to non-loopback host '0.0.0.0'" in captured.err
    assert "Generated auth token (shown once): generated-test-token-32bytes" in captured.out
    assert os.environ.get("LLM_INSPECTOR_TOKEN") == "generated-test-token-32bytes"
    assert os.environ.get("LLM_INSPECTOR_HOST") == "0.0.0.0"

    fake_uvicorn.run.assert_called_once()
    call_kwargs = fake_uvicorn.run.call_args.kwargs
    assert call_kwargs["host"] == "0.0.0.0"
    assert call_kwargs["port"] == 8765


def test_cli_subprocess_refuses_nonlocal_without_token(tmp_path: Path):
    repo_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo_root)
    env.pop("LLM_INSPECTOR_TOKEN", None)

    proc = subprocess.run(
        [sys.executable, "-m", "llm_inspector.cli", "ui", "--host", "0.0.0.0", "--no-browser"],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 1
    assert "Refusing to bind to non-loopback host" in proc.stderr


def test_cli_loopback_default_starts_without_token(monkeypatch, capsys):
    monkeypatch.delenv("LLM_INSPECTOR_TOKEN", raising=False)
    fake_uvicorn = mock.MagicMock()
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)

    args = cli._build_parser().parse_args(["ui", "--no-browser"])
    assert args.host == "127.0.0.1"
    cli.cmd_ui(args)

    captured = capsys.readouterr()
    assert "WARNING: Binding dashboard to non-loopback" not in captured.err
    fake_uvicorn.run.assert_called_once()
    assert fake_uvicorn.run.call_args.kwargs["host"] == "127.0.0.1"


def test_loopback_no_token_allows_requests(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "loopback.db")
    monkeypatch.delenv("LLM_INSPECTOR_TOKEN", raising=False)

    client = TestClient(server.app, base_url="http://127.0.0.1:8765")
    assert client.get("/").status_code == 200
    assert client.get("/api/stats/cost").status_code == 200


def test_token_auth_rejects_missing_or_wrong_and_accepts_bearer(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "auth.db")
    monkeypatch.setenv("LLM_INSPECTOR_TOKEN", "super-secret-token-123")

    client = TestClient(server.app, base_url="http://localhost:8765")

    # Missing token on API and UI
    r_api = client.get("/api/stats/cost")
    assert r_api.status_code == 401
    r_ui_json = client.get("/")
    assert r_ui_json.status_code == 401
    r_ui_html = client.get("/", headers={"Accept": "text/html"})
    assert r_ui_html.status_code == 401
    assert "Sign In" in r_ui_html.text

    # Wrong Bearer token
    r_bad = client.get("/api/stats/cost", headers={"Authorization": "Bearer wrong-token"})
    assert r_bad.status_code == 401

    # Query param token must not bypass API auth
    r_api_q = client.get("/api/stats/cost?token=super-secret-token-123")
    assert r_api_q.status_code == 401

    # Correct Bearer token
    r_ok = client.get("/api/stats/cost", headers={"Authorization": "Bearer super-secret-token-123"})
    assert r_ok.status_code == 200


def test_browser_login_and_query_token_sets_httponly_samesite_strict_cookie(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "cookie_auth.db")
    monkeypatch.setenv("LLM_INSPECTOR_TOKEN", "browser-secret-xyz")

    client = TestClient(server.app, base_url="http://localhost:8765")

    # Invalid login attempt -> 401
    r_bad = client.post(
        "/auth/login",
        json={"token": "wrong"},
        headers={"Origin": "http://localhost:8765"},
    )
    assert r_bad.status_code == 401

    # Valid POST /auth/login -> sets HttpOnly, SameSite=Strict cookie (not raw token)
    r_login = client.post(
        "/auth/login",
        json={"token": "browser-secret-xyz"},
        headers={"Origin": "http://localhost:8765"},
    )
    assert r_login.status_code == 200
    set_cookie = r_login.headers.get("set-cookie", "")
    assert "llm_inspector_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=strict" in set_cookie.lower() or "samesite=strict" in set_cookie.lower()
    assert "browser-secret-xyz" not in set_cookie

    # Subsequent API and UI calls work via cookie
    assert client.get("/api/stats/cost").status_code == 200
    assert client.get("/").status_code == 200

    # Also test GET /?token=... flow with a fresh client
    client2 = TestClient(server.app, base_url="http://localhost:8765")
    r_q = client2.get("/?token=browser-secret-xyz", follow_redirects=False)
    assert r_q.status_code == 302
    assert r_q.headers["location"] == "/"
    q_cookie = r_q.headers.get("set-cookie", "")
    assert "HttpOnly" in q_cookie
    assert "samesite=strict" in q_cookie.lower()
    assert client2.get("/api/stats/cost").status_code == 200
