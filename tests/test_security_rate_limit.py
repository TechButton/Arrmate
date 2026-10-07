"""Regression tests for H4: login rate limiter bypass via X-Forwarded-For."""
from types import SimpleNamespace

import pytest

from arrmate.auth.rate_limit import get_client_ip, login_limiter, login_user_limiter
from arrmate.config.settings import settings


def _req(peer, xff=None):
    headers = {"X-Forwarded-For": xff} if xff is not None else {}
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)


def test_xff_ignored_without_trusted_proxies():
    assert get_client_ip(_req("203.0.113.9", "1.2.3.4"), []) == "203.0.113.9"


def test_xff_ignored_when_peer_not_trusted():
    assert get_client_ip(_req("203.0.113.9", "1.2.3.4"), ["10.0.0.0/8"]) == "203.0.113.9"


def test_rightmost_untrusted_hop_used_behind_trusted_proxy():
    # attacker-supplied "6.6.6.6" on the left must not be used
    req = _req("10.0.0.2", "6.6.6.6, 198.51.100.7, 10.0.0.5")
    assert get_client_ip(req, ["10.0.0.0/8"]) == "198.51.100.7"


def test_garbage_in_chain_falls_back_to_peer():
    req = _req("10.0.0.2", "1.1.1.1, not-an-ip")
    assert get_client_ip(req, ["10.0.0.0/8"]) == "10.0.0.2"


def test_ipv6_proxy_supported():
    req = _req("fd00::1", "2001:db8::42")
    assert get_client_ip(req, ["fd00::/8"]) == "2001:db8::42"


def test_rotating_xff_does_not_bypass_ip_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxies", [])
    statuses = []
    for i in range(login_limiter.max_calls + 2):
        r = client.post(
            "/web/login",
            data={"username": f"nobody{i}", "password": "x", "next": "/web/"},
            headers={"X-Forwarded-For": f"9.9.9.{i}"},
            follow_redirects=False,
        )
        statuses.append(r.status_code)
    assert statuses[-1] == 429


def test_per_username_limit_independent_of_ip(client, monkeypatch, user_factory):
    """Failed attempts against one account are throttled even from many IPs."""
    user_factory("victim", "victim-password-1")
    # Take the per-IP limit out of the picture so only the per-username one applies
    monkeypatch.setattr(login_limiter, "max_calls", 10_000)
    statuses = []
    for i in range(login_user_limiter.max_calls + 1):
        r = client.post(
            "/web/login",
            data={"username": "Victim", "password": "wrong", "next": "/web/"},
            follow_redirects=False,
        )
        statuses.append(r.status_code)
    assert statuses[-1] == 429
    # ...and the correct password is also refused while the account is throttled
    r = client.post(
        "/web/login",
        data={"username": "victim", "password": "victim-password-1", "next": "/web/"},
        follow_redirects=False,
    )
    assert r.status_code == 429


def test_api_token_endpoint_per_username_limit(client, monkeypatch):
    monkeypatch.setattr(login_limiter, "max_calls", 10_000)
    statuses = []
    for _ in range(login_user_limiter.max_calls + 1):
        r = client.post("/api/v1/auth/token", json={"username": "admin", "password": "nope"})
        statuses.append(r.status_code)
    assert statuses[-1] == 429


async def test_successful_login_resets_username_counter():
    key = "user:someone"
    await login_user_limiter.hit(key)
    await login_user_limiter.reset(key)
    assert await login_user_limiter.is_blocked(key) == (False, 0)


@pytest.mark.parametrize("var", ["TRUSTED_PROXIES", "TRUSTED_PROXY"])
def test_trusted_proxies_env_names(monkeypatch, var):
    from arrmate.config.settings import Settings
    monkeypatch.setenv(var, "10.0.0.0/8, 192.168.1.1")
    assert Settings(_env_file=None).trusted_proxies == ["10.0.0.0/8", "192.168.1.1"]
