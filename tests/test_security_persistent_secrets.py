"""Regression tests for M3: session secret / Plex client ID regenerated on restart."""
import os
import stat
import sys

import pytest

from arrmate.auth import persistent_secrets
from arrmate.auth.manager import AuthManager
from arrmate.auth.plex_sso import get_plex_client_id, plex_client_id
from arrmate.config.settings import settings


@pytest.fixture(autouse=True)
def _no_secret_key(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "")
    monkeypatch.setattr(persistent_secrets, "_cache", {})


def _restart():
    """Simulate a process restart: drop in-memory caches and managers."""
    persistent_secrets._cache.clear()
    return AuthManager()


def test_secret_key_persisted_and_stable_across_restarts(_isolated_settings):
    first = AuthManager().get_secret_key()
    assert len(first) >= 64
    path = _isolated_settings / "secret_key"
    assert path.read_text().strip() == first
    assert _restart().get_secret_key() == first


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_secret_file_mode_0600(_isolated_settings):
    AuthManager().get_secret_key()
    mode = stat.S_IMODE(os.stat(_isolated_settings / "secret_key").st_mode)
    assert mode == 0o600


def test_explicit_secret_key_wins(monkeypatch, _isolated_settings):
    monkeypatch.setattr(settings, "secret_key", "explicit")
    assert AuthManager().get_secret_key() == "explicit"
    assert not (_isolated_settings / "secret_key").exists()


def test_session_survives_restart(client, user_factory, login_as):
    user_factory("sam", "sam-password-123")
    login_as("sam", "sam-password-123")
    _restart()
    assert client.get("/web/help", follow_redirects=False).status_code == 200


def test_plex_client_id_persisted(_isolated_settings):
    cid = get_plex_client_id()
    assert len(cid) == 32
    persistent_secrets._cache.clear()
    assert get_plex_client_id() == cid
    assert (_isolated_settings / "plex_client_id").read_text().strip() == cid


def test_plex_client_id_keeps_legacy_value_when_secret_key_set(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "operator-secret")
    assert get_plex_client_id() == plex_client_id("operator-secret")


def test_unwritable_data_dir_falls_back(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise OSError("read-only")
    monkeypatch.setattr(persistent_secrets, "load_or_create", boom)
    mgr = AuthManager()
    assert mgr.get_secret_key() == mgr.get_secret_key()
