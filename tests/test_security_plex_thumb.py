"""Regression tests for H1: SSRF / Plex token theft via /web/plex/thumb."""
import pytest

from arrmate.config.settings import settings

PLEX = "http://plex.internal:32400"


@pytest.fixture
def plex_configured(monkeypatch):
    monkeypatch.setattr(settings, "plex_url", PLEX)
    monkeypatch.setattr(settings, "plex_token", "SECRET-PLEX-TOKEN")


@pytest.fixture
def logged_in(client, user_factory, login_as):
    user_factory("viewer", "viewer-password-1", role="user")
    login_as("viewer", "viewer-password-1")
    return client


@pytest.mark.parametrize("path", [
    "@attacker.tld/x",
    "/library/@attacker.tld/x",
    "//attacker.tld/library/x",
    "/library//attacker.tld/x",
    "http://attacker.tld/library/x",
    "https:attacker.tld",
    "/library/../../etc/passwd",
    "/library/%2e%2e/secret",
    "/library/metadata/1\\thumb",
    "/library/metadata/1\r\nX-Injected: 1",
    "/library/metadata/1#frag",
    "/:/prefs",
    "/identity",
    "library/metadata/1/thumb",
])
def test_unsafe_paths_rejected_without_outbound_request(
    logged_in, plex_configured, httpx_mock, path
):
    resp = logged_in.get("/web/plex/thumb", params={"path": path})
    assert resp.status_code == 400
    # httpx_mock fails the test on any unexpected outbound request
    assert httpx_mock.get_requests() == []


def test_build_url_keeps_plex_origin():
    from arrmate.interfaces.web.routes import _build_plex_thumb_url
    assert _build_plex_thumb_url(PLEX, "/library/metadata/1/thumb/2") == (
        PLEX + "/library/metadata/1/thumb/2"
    )
    assert _build_plex_thumb_url(PLEX, "@evil.tld/library/x") is None
    # Base URL with a path prefix is preserved and host still matches
    assert _build_plex_thumb_url("https://h.example/plex", "/library/a") == (
        "https://h.example/plex/library/a"
    )


def test_valid_image_is_proxied_with_nosniff(logged_in, plex_configured, httpx_mock):
    httpx_mock.add_response(
        url=PLEX + "/library/metadata/42/thumb/1700000000",
        content=b"\x89PNG....",
        headers={"Content-Type": "image/png"},
    )
    resp = logged_in.get(
        "/web/plex/thumb", params={"path": "/library/metadata/42/thumb/1700000000"}
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["x-content-type-options"] == "nosniff"
    sent = httpx_mock.get_requests()
    assert len(sent) == 1
    assert sent[0].url.host == "plex.internal"
    assert sent[0].headers["X-Plex-Token"] == "SECRET-PLEX-TOKEN"


@pytest.mark.parametrize("ctype", ["text/html", "application/json", "image/svg+xml", ""])
def test_non_image_content_type_rejected(logged_in, plex_configured, httpx_mock, ctype):
    httpx_mock.add_response(
        url=PLEX + "/library/metadata/42/thumb/1",
        content=b"<script>alert(1)</script>",
        headers={"Content-Type": ctype} if ctype else {},
    )
    resp = logged_in.get("/web/plex/thumb", params={"path": "/library/metadata/42/thumb/1"})
    assert resp.status_code == 415
    assert b"<script>" not in resp.content


def test_thumb_requires_login(client, plex_configured, httpx_mock):
    resp = client.get(
        "/web/plex/thumb",
        params={"path": "/library/metadata/1/thumb/1"},
        follow_redirects=False,
    )
    assert resp.status_code in (303, 401)
    assert httpx_mock.get_requests() == []
