"""Regression tests for M6 (API keys in user-visible errors/logs) and generic errors."""
import logging

import httpx
import pytest

from arrmate.config.settings import settings
from arrmate.core.models import ActionType, Intent, MediaType
from arrmate.core.redact import REDACTED, install_log_redaction, redact, safe_error

SAB_KEY = "sabkey0123456789abcdef"


@pytest.mark.parametrize("text, secret", [
    ("Client error '403' for url 'http://sab:8080/api?apikey=abc123def&mode=queue'", "abc123def"),
    ("GET http://ll:5299/api?cmd=getVersion&apikey=LLKEY999", "LLKEY999"),
    ("https://api.themoviedb.org/3/x?api_key=tmdbsecret1&page=1", "tmdbsecret1"),
    ("http://plex:32400/x?X-Plex-Token=plextok123", "plextok123"),
    ("http://user:hunter22@qbit:8080/api", "hunter22"),
    ("headers={'X-Api-Key': 'abcdef123456'}", "abcdef123456"),
    ("Authorization: Bearer amt_supersecret", "amt_supersecret"),
])
def test_redact_patterns(text, secret):
    out = redact(text)
    assert secret not in out
    assert REDACTED in out


def test_redact_configured_secret_literal(monkeypatch):
    monkeypatch.setattr(settings, "sabnzbd_api_key", SAB_KEY)
    assert SAB_KEY not in redact(f"weird error mentioning {SAB_KEY} somewhere")


def test_redact_leaves_normal_text_alone():
    text = "Could not find movie 'Heat' (monkey=1, keyboard)"
    assert redact(text) == text


async def test_sabnzbd_http_error_is_redacted(httpx_mock):
    from arrmate.clients.sabnzbd import SABnzbdClient

    httpx_mock.add_response(status_code=403)
    client = SABnzbdClient("http://sab.internal:8080", SAB_KEY)
    with pytest.raises(httpx.HTTPStatusError) as ei:
        await client._get("queue")
    await client.close()
    assert SAB_KEY in str(ei.value)  # httpx itself leaks it...
    assert SAB_KEY not in safe_error(ei.value)  # ...we don't


def test_log_records_are_redacted(caplog):
    install_log_redaction()
    log = logging.getLogger("arrmate.test.redaction")
    url = httpx.URL(f"http://sab:8080/api?apikey={SAB_KEY}&mode=queue")
    with caplog.at_level(logging.INFO, logger="arrmate.test.redaction"):
        log.info("HTTP Request: %s %s", "GET", url)
        log.error(f"Error discovering SABnzbd: http://sab/api?apikey={SAB_KEY}")
        try:
            raise RuntimeError(f"boom http://x/api?apikey={SAB_KEY}")
        except RuntimeError:
            log.exception("failed")
    text = caplog.text
    assert SAB_KEY not in text
    assert REDACTED in text


def test_downloads_panel_does_not_show_api_key(client, user_factory, login_as, monkeypatch,
                                                httpx_mock):
    monkeypatch.setattr(settings, "sabnzbd_url", "http://sab.internal:8080")
    monkeypatch.setattr(settings, "sabnzbd_api_key", SAB_KEY)
    httpx_mock.add_response(status_code=403, is_reusable=True)
    user_factory("pu", "power-password-1", role="power_user")
    login_as("pu", "power-password-1")
    resp = client.get("/web/downloads/status")
    assert resp.status_code == 200
    assert SAB_KEY not in resp.text


@pytest.fixture
def boom_executor(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock
    from arrmate.interfaces.web import routes

    ex = MagicMock()
    ex.execute = AsyncMock(side_effect=RuntimeError(
        f"Client error for url 'http://sab:8080/api?apikey={SAB_KEY}' at /app/src/x.py"
    ))
    monkeypatch.setattr(routes, "get_executor", lambda: ex)
    return ex


@pytest.mark.parametrize("role", ["user", "admin"])
def test_command_errors_are_generic_and_redacted(
    client, user_factory, login_as, fake_pipeline, boom_executor, role
):
    fake_pipeline(Intent(action=ActionType.LIST, media_type=MediaType.MOVIE))
    user_factory("e_" + role, "error-password-1", role=role)
    login_as("e_" + role, "error-password-1")
    resp = client.post("/web/command/execute", data={"command": "list movies"})
    assert resp.status_code == 200
    assert SAB_KEY not in resp.text
    assert "Something went wrong" in resp.text
    if role == "user":
        assert "/app/src/x.py" not in resp.text


def test_fatal_render_error_shows_no_traceback(
    client, user_factory, login_as, fake_pipeline, fake_executor, monkeypatch
):
    from arrmate.interfaces.web import routes

    fake_pipeline(Intent(action=ActionType.LIST, media_type=MediaType.MOVIE))
    user_factory("t", "trace-password-1", role="admin")
    login_as("t", "trace-password-1")

    real = routes.templates.TemplateResponse

    def broken(request, name, *a, **k):
        if name == "partials/execution_result.html":
            raise RuntimeError("secret internal detail /data/users.db")
        return real(request, name, *a, **k)

    monkeypatch.setattr(routes.templates, "TemplateResponse", broken)
    resp = client.post("/web/command/execute", data={"command": "list movies"})
    assert "Internal server error" in resp.text
    assert "Traceback" not in resp.text
    assert "/data/users.db" not in resp.text
