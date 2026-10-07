"""Regression tests for H2: default admin credentials and API token issuance."""
import logging
import re
from datetime import datetime, timedelta, timezone

import bcrypt
import pytest

from arrmate.auth import user_db
from arrmate.config.settings import settings


def _admin():
    return user_db.get_user_by_username("admin")


def test_fresh_install_admin_gets_random_password(capsys, caplog):
    with caplog.at_level(logging.DEBUG):
        user_db.init_db()
    admin = _admin()
    assert admin and admin["role"] == "admin" and admin["must_change_password"] == 1
    assert not bcrypt.checkpw(b"changeme123", admin["password_hash"].encode())

    err = capsys.readouterr().err
    m = re.search(r"password: (\S+)", err)
    assert m, "initial password must be printed once to the container log (stderr)"
    password = m.group(1)
    assert len(password) >= 20
    assert bcrypt.checkpw(password.encode(), admin["password_hash"].encode())
    # ...but never through the logging module
    assert password not in " ".join(caplog.messages)

    # A second startup must not print (or change) anything
    user_db.init_db()
    assert "password:" not in capsys.readouterr().err
    assert _admin()["password_hash"] == admin["password_hash"]


def test_initial_admin_password_setting_is_used(monkeypatch, capsys):
    monkeypatch.setattr(settings, "initial_admin_password", "my-chosen-initial-pw")
    user_db.init_db()
    assert user_db.verify_user("admin", "my-chosen-initial-pw")
    assert "my-chosen-initial-pw" not in capsys.readouterr().err


def _seed_legacy_admin(password: bytes):
    user_db.init_db()
    with user_db._get_conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE username='admin'",
            (bcrypt.hashpw(password, bcrypt.gensalt()).decode(),),
        )
        conn.commit()
    user_db._db_ready = True  # don't let lazy init run the upgrade check early


def test_existing_factory_default_password_is_rotated(capsys):
    _seed_legacy_admin(b"changeme123")
    admin_id = _admin()["id"]
    user_db.create_api_token(admin_id, "old")
    capsys.readouterr()

    user_db.init_db()  # simulated upgrade/restart

    assert user_db.verify_user("admin", "changeme123") is None
    assert "factory-default password replaced" in capsys.readouterr().err
    assert user_db.list_api_tokens(admin_id) == []


def test_existing_non_default_password_untouched(capsys):
    _seed_legacy_admin(b"something-else-entirely")
    capsys.readouterr()
    user_db.init_db()
    assert user_db.verify_user("admin", "something-else-entirely")
    assert "password:" not in capsys.readouterr().err


def test_token_endpoint_refuses_while_password_change_required(client):
    user_db.init_db()
    user_db.reset_admin_password("admin")  # known state: must_change_password=1
    pw = user_db.reset_admin_password("admin")
    resp = client.post("/api/v1/auth/token", json={"username": "admin", "password": pw})
    assert resp.status_code == 403
    assert user_db.list_api_tokens(_admin()["id"]) == []


def test_token_endpoint_issues_expiring_token_after_password_change(client):
    user_db.init_db()
    pw = user_db.reset_admin_password("admin")
    assert user_db.change_password(_admin()["id"], "a-brand-new-password")
    resp = client.post(
        "/api/v1/auth/token",
        json={"username": "admin", "password": "a-brand-new-password"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["expires_at"], "API tokens must expire by default"
    exp = datetime.fromisoformat(body["expires_at"])
    max_life = timedelta(days=settings.api_token_default_expiry_days)
    assert exp - datetime.now(timezone.utc) <= max_life
    assert pw != "a-brand-new-password"


def test_existing_token_rejected_when_password_change_required():
    user_db.init_db()
    user = user_db.create_user("bob", "bob-password-123", role="admin")
    _, token = user_db.create_api_token(user["id"], "t")
    assert user_db.validate_api_token(token)
    with user_db._get_conn() as conn:
        conn.execute("UPDATE users SET must_change_password = 1 WHERE id = ?", (user["id"],))
        conn.commit()
    assert user_db.validate_api_token(token) is None


@pytest.mark.parametrize("requested, default, maximum, expected", [
    (None, 90, 365, 90),
    (10_000, 90, 365, 365),
    (7, 90, 365, 7),
    (None, 0, 365, 365),
    (None, 0, 0, None),
    (5000, 0, 0, 5000),
])
def test_token_expiry_policy(monkeypatch, requested, default, maximum, expected):
    monkeypatch.setattr(settings, "api_token_default_expiry_days", default)
    monkeypatch.setattr(settings, "api_token_max_expiry_days", maximum)
    assert user_db.effective_token_expiry_days(requested) == expected


def test_legacy_non_expiring_tokens_get_expiry_on_startup():
    user_db.init_db()
    user = user_db.create_user("carol", "carol-password-1", role="user")
    tid, _ = user_db.create_api_token(user["id"], "legacy")
    with user_db._get_conn() as conn:
        conn.execute("UPDATE api_tokens SET expires_at = NULL WHERE id = ?", (tid,))
        conn.commit()
    user_db.init_db()
    tok = next(t for t in user_db.list_api_tokens(user["id"]) if t["id"] == tid)
    assert tok["expires_at"] is not None


def test_login_page_does_not_reveal_default_credentials(client):
    user_db.init_db()
    resp = client.get("/web/login")
    assert resp.status_code == 200
    assert "changeme123" not in resp.text
    assert "Default credentials" not in resp.text


def test_reset_admin_password_cli(capsys):
    from typer.testing import CliRunner
    from arrmate.interfaces.cli.main import app as cli

    user_db.init_db()
    result = CliRunner().invoke(cli, ["reset-admin-password"])
    assert result.exit_code == 0, result.output
    pw = re.search(r"New password for admin: (\S+)", result.output).group(1)
    assert user_db.verify_user("admin", pw)
    assert _admin()["must_change_password"] == 1
