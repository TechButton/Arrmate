"""Regression tests for M1: Plex SSO auto-provisioned enabled accounts by default."""
import json
from unittest.mock import AsyncMock

import pytest

from arrmate.auth import user_db
from arrmate.config import service_config
from arrmate.config.settings import Settings, settings


def test_default_requires_approval(monkeypatch):
    for var in ("PLEX_SSO_REQUIRE_APPROVAL", "PLEX_SSO_ALLOWED_EMAILS"):
        monkeypatch.delenv(var, raising=False)
    assert Settings(_env_file=None).plex_sso_approval_required() is True


def test_allowlist_without_explicit_setting_auto_approves(monkeypatch):
    monkeypatch.setenv("PLEX_SSO_ALLOWED_EMAILS", "a@example.com")
    monkeypatch.delenv("PLEX_SSO_REQUIRE_APPROVAL", raising=False)
    assert Settings(_env_file=None).plex_sso_approval_required() is False


@pytest.mark.parametrize("raw, expected", [("true", True), ("false", False)])
def test_explicit_setting_wins(monkeypatch, raw, expected):
    monkeypatch.setenv("PLEX_SSO_ALLOWED_EMAILS", "a@example.com")
    monkeypatch.setenv("PLEX_SSO_REQUIRE_APPROVAL", raw)
    assert Settings(_env_file=None).plex_sso_approval_required() is expected


@pytest.fixture
def plex_callback(monkeypatch):
    """Drive /web/auth/plex/callback with a fake, already-authorised Plex PIN."""
    from arrmate.interfaces.web import routes

    monkeypatch.setattr(settings, "plex_sso_enabled", True)
    monkeypatch.setattr(settings, "plex_sso_allowed_emails", [])
    monkeypatch.setattr(settings, "plex_sso_require_approval", None)
    monkeypatch.setattr(routes, "get_plex_state", lambda req, key: (123, "/web/"))
    monkeypatch.setattr(routes, "validate_pin", AsyncMock(return_value="plex-auth-token"))
    monkeypatch.setattr(routes, "get_plex_user", AsyncMock(return_value={
        "uuid": "plex-uuid-1", "username": "stranger", "email": "stranger@example.com",
    }))

    def _call(client):
        return client.get("/web/auth/plex/callback", follow_redirects=False)
    return _call


def test_unknown_plex_account_created_disabled_by_default(client, plex_callback):
    resp = plex_callback(client)
    assert resp.status_code == 303
    assert "pending" in resp.headers["location"].lower()
    assert "arrmate_session" not in resp.headers.get("set-cookie", "")
    u = user_db.get_user_by_plex_id("plex-uuid-1")
    assert u is not None and u["enabled"] == 0


def test_allowlisted_plex_account_enabled(client, plex_callback, monkeypatch):
    monkeypatch.setattr(settings, "plex_sso_allowed_emails", ["stranger@example.com"])
    resp = plex_callback(client)
    assert resp.status_code == 303
    assert "arrmate_session" in resp.headers.get("set-cookie", "")
    assert user_db.get_user_by_plex_id("plex-uuid-1")["enabled"] == 1


def test_legacy_saved_false_is_not_carried_forward(monkeypatch, tmp_path):
    path = service_config._config_path()
    path.write_text(json.dumps({"plex_sso_require_approval": False}))
    monkeypatch.delenv("PLEX_SSO_REQUIRE_APPROVAL", raising=False)
    monkeypatch.setattr(settings, "plex_sso_require_approval", None)
    service_config.apply_saved_config()
    assert settings.plex_sso_approval_required() is True


def test_new_saved_false_is_respected(monkeypatch):
    monkeypatch.delenv("PLEX_SSO_REQUIRE_APPROVAL", raising=False)
    monkeypatch.setattr(settings, "plex_sso_require_approval", None)
    service_config.save_service_config({"plex_sso_default_role": "user"})  # box unchecked
    monkeypatch.setattr(settings, "plex_sso_require_approval", None)  # simulate restart
    service_config.apply_saved_config()
    assert settings.plex_sso_approval_required() is False


def test_saving_unrelated_form_keeps_sso_settings(monkeypatch):
    monkeypatch.setattr(settings, "plex_sso_enabled", True)
    monkeypatch.setattr(settings, "plex_sso_require_approval", True)
    service_config.save_service_config({"tmdb_api_key": "x"})
    assert settings.plex_sso_enabled is True
    assert settings.plex_sso_require_approval is True
