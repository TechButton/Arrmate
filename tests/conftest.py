"""Shared pytest fixtures.

Isolation rules for the whole suite:
- The developer's ``.env`` is never loaded (settings are imported from an empty
  temporary working directory, so pydantic-settings cannot find it).
- Every test gets its own empty data directory (users.db, secret files, ...).
- No test may talk to a real Sonarr/Radarr/Plex/LLM service: service URLs are
  cleared, and anything that needs HTTP must use ``httpx_mock`` or mocks.
"""

import os
import tempfile

# Must run before anything imports arrmate.config.settings.
_ORIG_CWD = os.getcwd()
_IMPORT_DIR = tempfile.mkdtemp(prefix="arrmate-test-")
os.environ.setdefault("COOKIE_SECURE", "true")
os.environ["AUTH_DATA_DIR"] = _IMPORT_DIR
os.chdir(_IMPORT_DIR)
try:
    from arrmate.config.settings import settings as _settings  # noqa: E402
finally:
    os.chdir(_ORIG_CWD)

import bcrypt as _bcrypt  # noqa: E402
import pytest  # noqa: E402

# Cheap bcrypt work factor for tests only (production uses the library default).
_orig_gensalt = _bcrypt.gensalt
_bcrypt.gensalt = lambda rounds=4, prefix=b"2b": _orig_gensalt(4, prefix)

_SERVICE_FIELDS = [
    name for name in type(_settings).model_fields
    if name.endswith(("_url", "_api_key", "_token", "_username", "_password"))
    and name not in ("ollama_base_url",)
]


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path, monkeypatch):
    """Point every test at a fresh data dir and clear all service credentials."""
    from arrmate.auth import user_db
    from arrmate.auth import rate_limit

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(_settings, "auth_data_dir", str(data_dir))
    monkeypatch.setattr(_settings, "secret_key", "test-secret-key-for-pytest-only")
    for field in _SERVICE_FIELDS:
        monkeypatch.setattr(_settings, field, None)
    monkeypatch.setattr(_settings, "ollama_base_url", "http://127.0.0.1:9")
    monkeypatch.setattr(user_db, "_db_ready", False)
    for obj in vars(rate_limit).values():
        if isinstance(obj, rate_limit.RateLimiter):
            obj._counters.clear()
    yield data_dir


@pytest.fixture
def app():
    """The FastAPI app (startup hooks are NOT run — no service discovery)."""
    from arrmate.interfaces.api.app import app as _app
    yield _app
    _app.dependency_overrides.clear()


@pytest.fixture
def client(app):
    """TestClient that sends a same-origin Origin header like a browser would."""
    from fastapi.testclient import TestClient
    return TestClient(
        app,
        raise_server_exceptions=False,
        base_url="https://testserver",
        headers={"Origin": "https://testserver"},
    )


def make_user(username="alice", password="correct-horse-battery", role="user", enabled=True):
    """Create a DB user and return the row dict."""
    from arrmate.auth import user_db
    user_db._ensure_db()
    user = user_db.create_user(username, password, role=role)
    assert user is not None
    if not enabled:
        user_db.update_user(user["id"], enabled=0)
        user = user_db.get_user_by_id(user["id"])
    return user


def login(client, username, password):
    """Log in through the real login form; returns the response."""
    return client.post(
        "/web/login",
        data={"username": username, "password": password, "next": "/web/"},
        follow_redirects=False,
    )


@pytest.fixture
def user_factory():
    return make_user


@pytest.fixture
def login_as(client):
    def _login(username, password):
        resp = login(client, username, password)
        assert resp.status_code == 303, resp.text
        return resp
    return _login


@pytest.fixture
def fake_pipeline(monkeypatch):
    """Replace the LLM parser and intent engine used by the web routes.

    Call ``fake_pipeline(intent)``; returns the parser mock so tests can assert
    whether (and how often) the LLM was consulted.
    """
    from unittest.mock import AsyncMock, MagicMock
    from arrmate.interfaces.web import routes

    def _install(intent):
        parser = MagicMock()
        parser.parse = AsyncMock(side_effect=lambda cmd: intent.model_copy(deep=True))
        engine = MagicMock()
        engine.enrich = AsyncMock(side_effect=lambda i: i)
        engine.validate = MagicMock(return_value=[])
        monkeypatch.setattr(routes, "get_parser", AsyncMock(return_value=parser))
        monkeypatch.setattr(routes, "get_engine", lambda: engine)
        return parser

    return _install


@pytest.fixture
def fake_executor(monkeypatch):
    """Replace the executor used by the web routes; returns the mock."""
    from unittest.mock import AsyncMock, MagicMock
    from arrmate.core.models import ExecutionResult
    from arrmate.interfaces.web import routes

    ex = MagicMock()
    ex.execute = AsyncMock(return_value=ExecutionResult(success=True, message="done"))
    monkeypatch.setattr(routes, "get_executor", lambda: ex)
    return ex
