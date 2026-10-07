"""Regression tests for M2 (stateless sessions) and M4 (legacy auth.json fallback)."""
import json

import bcrypt
import pytest

from arrmate.auth import user_db
from arrmate.auth.session import SESSION_COOKIE, create_session_token
from arrmate.config.settings import settings

ADMIN_ONLY = "/web/admin"
ANY_USER = "/web/help"


def _status(client, path):
    return client.get(path, follow_redirects=False).status_code


@pytest.fixture
def admin_session(client, user_factory, login_as):
    user = user_factory("boss", "boss-password-1", role="admin")
    login_as("boss", "boss-password-1")
    assert _status(client, ADMIN_ONLY) == 200
    return user


def test_disabled_user_loses_access_immediately(client, admin_session):
    user_db.update_user(admin_session["id"], enabled=0)
    assert _status(client, ANY_USER) == 303  # redirected to login


def test_deleted_user_loses_access_immediately(client, admin_session):
    user_db.delete_user(admin_session["id"])
    assert _status(client, ANY_USER) == 303


def test_demoted_admin_loses_admin_routes_immediately(client, admin_session):
    user_db.update_user(admin_session["id"], role="user")
    assert _status(client, ADMIN_ONLY) == 403
    assert _status(client, ANY_USER) == 200


def test_promoted_user_gets_role_from_db(client, user_factory, login_as):
    u = user_factory("pleb", "pleb-password-1", role="user")
    login_as("pleb", "pleb-password-1")
    assert _status(client, ADMIN_ONLY) == 403
    user_db.update_user(u["id"], role="admin")
    assert _status(client, ADMIN_ONLY) == 200


def test_forged_role_in_cookie_is_ignored(client, user_factory):
    """A validly signed cookie claiming 'admin' only gets the DB role."""
    u = user_factory("pleb", "pleb-password-1", role="user")
    token = create_session_token(u["id"], "pleb", "admin", settings.secret_key)
    client.cookies.set(SESSION_COOKIE, token)
    assert _status(client, ADMIN_ONLY) == 403


def test_logout_invalidates_copied_cookie(client, admin_session):
    stolen = client.cookies.get(SESSION_COOKIE)
    client.get("/web/logout", follow_redirects=False)
    client.cookies.set(SESSION_COOKIE, stolen)
    assert _status(client, ANY_USER) == 303


def test_password_change_invalidates_other_sessions(app, client, admin_session):
    from fastapi.testclient import TestClient

    other = TestClient(app, base_url="https://testserver", headers={"Origin": "https://testserver"})
    other.cookies.set(SESSION_COOKIE, client.cookies.get(SESSION_COOKIE))
    assert _status(other, ANY_USER) == 200

    resp = client.post(
        "/web/change-password",
        data={
            "current_password": "boss-password-1",
            "new_password": "boss-password-2",
            "confirm_password": "boss-password-2",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    # This browser got a fresh cookie and stays signed in...
    assert _status(client, ANY_USER) == 200
    # ...every other copy of the old cookie is dead.
    assert _status(other, ANY_USER) == 303


def test_short_new_password_rejected(client, admin_session):
    resp = client.post(
        "/web/change-password",
        data={"current_password": "boss-password-1", "new_password": "abcd",
              "confirm_password": "abcd"},
        follow_redirects=False,
    )
    assert resp.status_code == 422
    assert user_db.verify_user("boss", "boss-password-1")


def test_legacy_cookie_format_rejected(client):
    from itsdangerous import URLSafeTimedSerializer

    user_db.init_db()
    legacy = URLSafeTimedSerializer(settings.secret_key).dumps({"user": "admin"})
    client.cookies.set(SESSION_COOKIE, legacy)
    assert _status(client, ADMIN_ONLY) == 303


def _write_auth_json(data_dir, username, password):
    (data_dir / "auth.json").write_text(json.dumps({
        "username": username,
        "password_hash": bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(),
        "enabled": True,
    }))


def test_auth_json_migrated_then_retired(_isolated_settings):
    data_dir = _isolated_settings
    _write_auth_json(data_dir, "oldadmin", "old-password-1")
    user_db.init_db()
    assert user_db.verify_user("oldadmin", "old-password-1")["role"] == "admin"
    assert not (data_dir / "auth.json").exists()
    assert (data_dir / "auth.json.migrated").exists()


def test_stale_auth_json_no_longer_logs_in(client, _isolated_settings, user_factory):
    """After migration, the old auth.json password must not grant admin."""
    data_dir = _isolated_settings
    user_factory("oldadmin", "new-db-password-1", role="admin")
    _write_auth_json(data_dir, "oldadmin", "old-json-password")

    resp = client.post(
        "/web/login",
        data={"username": "oldadmin", "password": "old-json-password", "next": "/web/"},
        follow_redirects=False,
    )
    assert resp.status_code == 401
    assert SESSION_COOKIE not in resp.cookies

    user_db.init_db()  # next startup retires the stale file
    assert not (data_dir / "auth.json").exists()
