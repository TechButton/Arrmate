"""Tests for the LOW-severity hardening: CSRF Origin check and admin-only API docs."""
import pytest
from fastapi.testclient import TestClient

from arrmate.config.settings import settings


@pytest.fixture
def bare_client(app):
    """A client that sends no Origin header unless a test adds one."""
    return TestClient(app, base_url="https://testserver", raise_server_exceptions=False)


def _post_login(c, **headers):
    return c.post(
        "/web/login",
        data={"username": "x", "password": "y", "next": "/web/"},
        headers=headers,
        follow_redirects=False,
    )


def test_cross_site_origin_blocked(bare_client):
    assert _post_login(bare_client, Origin="https://evil.example").status_code == 403


def test_null_origin_blocked(bare_client):
    assert _post_login(bare_client, Origin="null").status_code == 403


def test_cross_site_referer_blocked(bare_client):
    r = _post_login(bare_client, Referer="https://evil.example/page")
    assert r.status_code == 403


def test_sec_fetch_cross_site_without_origin_blocked(bare_client):
    assert _post_login(bare_client, **{"Sec-Fetch-Site": "cross-site"}).status_code == 403


@pytest.mark.parametrize("headers", [
    {"Origin": "https://testserver"},
    {"Origin": "https://testserver:443"},
    {"Referer": "https://testserver/web/login"},
    {},  # non-browser client without Origin/Referer
])
def test_same_origin_allowed(bare_client, headers):
    assert _post_login(bare_client, **headers).status_code == 401  # reached the handler


def test_forwarded_host_and_trusted_origins(bare_client, monkeypatch):
    r = _post_login(
        bare_client, Origin="https://arrmate.example.com",
        **{"X-Forwarded-Host": "arrmate.example.com"},
    )
    assert r.status_code == 401
    monkeypatch.setattr(settings, "csrf_trusted_origins", ["https://media.example.org"])
    assert _post_login(bare_client, Origin="https://media.example.org").status_code == 401
    monkeypatch.setattr(settings, "arrmate_base_url", "https://base.example.net/")
    assert _post_login(bare_client, Origin="https://base.example.net").status_code == 401


def test_api_bearer_endpoints_not_affected(bare_client):
    r = bare_client.post(
        "/api/v1/auth/token",
        json={"username": "x", "password": "y"},
        headers={"Origin": "https://evil.example"},
    )
    assert r.status_code == 401


def test_csrf_check_can_be_disabled(bare_client, monkeypatch):
    monkeypatch.setattr(settings, "csrf_protection", False)
    assert _post_login(bare_client, Origin="https://evil.example").status_code == 401


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_require_admin(client, user_factory, login_as, path):
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 303 and "/web/login" in r.headers["location"]

    user_factory("plain", "plain-password-1", role="user")
    login_as("plain", "plain-password-1")
    assert client.get(path, follow_redirects=False).status_code == 403


def test_docs_visible_to_admin(client, user_factory, login_as):
    user_factory("adm", "adm-password-1", role="admin")
    login_as("adm", "adm-password-1")
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "/api/v1/execute" in r.json()["paths"]
    assert client.get("/docs").status_code == 200
