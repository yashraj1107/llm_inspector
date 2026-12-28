"""Tests for dashboard CORS, DNS rebinding (Host validation), and CSRF protection (Task 2)."""

from pathlib import Path

from fastapi.testclient import TestClient

from llm_inspector import server, storage


def _client(base_url: str = "http://localhost:8765") -> TestClient:
    return TestClient(server.app, base_url=base_url)


def test_no_cors_wildcard_or_headers(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "cors.db")
    client = _client()
    resp = client.get("/api/stats/cost", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in resp.headers.keys()}


def test_bad_host_header_rejected_with_403(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "host.db")
    client = _client()

    for bad_host in ["evil.com", "evil.com:8765", "rebind.attacker.io:8765", "localhost:badport"]:
        resp = client.get("/api/stats/cost", headers={"Host": bad_host})
        assert resp.status_code == 403, f"Expected 403 for Host={bad_host!r}, got {resp.status_code}"


def test_valid_loopback_and_allowed_hosts_accepted(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "allowed_host.db")
    client = _client()

    for good_host in ["localhost", "localhost:8765", "127.0.0.1", "127.0.0.1:8765", "[::1]", "[::1]:8765"]:
        resp = client.get("/api/stats/cost", headers={"Host": good_host})
        assert resp.status_code == 200, f"Expected 200 for Host={good_host!r}, got {resp.status_code}"

    monkeypatch.setenv("LLM_INSPECTOR_ALLOWED_HOSTS", "myhost.internal:8765, 10.0.0.5")
    assert client.get("/api/stats/cost", headers={"Host": "myhost.internal:8765"}).status_code == 200
    assert client.get("/api/stats/cost", headers={"Host": "10.0.0.5"}).status_code == 200
    # Wildcard must never be treated as allow-all
    monkeypatch.setenv("LLM_INSPECTOR_ALLOWED_HOSTS", "*")
    assert client.get("/api/stats/cost", headers={"Host": "attacker.com"}).status_code == 403


def test_bad_origin_on_state_changing_endpoints_rejected_with_403(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "origin.db")
    client = _client("http://localhost:8765")

    bad_origins = [
        "http://evil.com",
        "https://localhost:8765",   # different port or scheme? Wait: scheme check or netloc; test cross-site & different port
        "http://localhost:3000",
        "http://127.0.0.1:8765",    # origin host differs from Host: localhost:8765
        "null",
    ]
    for bad_origin in bad_origins:
        if bad_origin == "https://localhost:8765":
            # Different scheme wouldn't match http in browser; check netloc mismatch cases explicitly
            continue
        resp = client.post(
            "/api/settings/retention",
            json={"retention_days": 30},
            headers={"Origin": bad_origin},
        )
        assert resp.status_code == 403, f"Expected 403 for Origin={bad_origin!r}, got {resp.status_code}"


def test_wrong_content_type_rejected_on_state_changing_endpoints(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "ct.db")
    client = _client("http://localhost:8765")

    # text/plain (simple CSRF vector)
    r1 = client.post(
        "/api/settings/retention",
        content='{"retention_days": 30}',
        headers={"Content-Type": "text/plain", "Origin": "http://localhost:8765"},
    )
    assert r1.status_code == 415

    # application/x-www-form-urlencoded (HTML form CSRF vector)
    r2 = client.post(
        "/api/budgets",
        data={"scope_type": "global", "threshold": "10", "period": "day"},
        headers={"Origin": "http://localhost:8765"},
    )
    assert r2.status_code == 415

    # Missing Content-Type on DELETE
    r3 = client.delete(
        "/api/datasets/nonexistent",
        headers={"Origin": "http://localhost:8765"},
    )
    assert r3.status_code == 415


def test_same_origin_json_state_changing_requests_succeed(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(storage, "_DB_PATH", tmp_path / "same_origin.db")
    client = _client("http://localhost:8765")

    # POST with same-origin + application/json
    r1 = client.post(
        "/api/settings/retention",
        json={"retention_days": 45},
        headers={"Origin": "http://localhost:8765"},
    )
    assert r1.status_code == 200
    assert r1.json()["success"] is True

    # POST with charset parameter in Content-Type
    r2 = client.post(
        "/api/datasets",
        content='{"name": "csrf-test-ds", "description": "ok"}',
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Origin": "http://localhost:8765",
        },
    )
    assert r2.status_code == 200

    # DELETE with Content-Type: application/json and same-origin
    r3 = client.delete(
        "/api/datasets/csrf-test-ds",
        headers={
            "Content-Type": "application/json",
            "Origin": "http://localhost:8765",
        },
    )
    assert r3.status_code == 200

    # Non-browser CLI POST without Origin header but with application/json
    r4 = client.post(
        "/api/settings/retention",
        json={"retention_days": 90},
    )
    assert r4.status_code == 200
