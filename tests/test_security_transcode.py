"""Regression tests for H3: low-privilege users triggering destructive transcodes."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from arrmate.config.settings import Settings, settings
from arrmate.core.models import ActionType, Intent, MediaType

TRANSCODE = Intent(action=ActionType.TRANSCODE, media_type=MediaType.MOVIE, title="Heat")


@pytest.fixture
def as_role(client, user_factory, login_as):
    def _as(role):
        user_factory(f"u_{role}", "role-password-123", role=role)
        login_as(f"u_{role}", "role-password-123")
        return client
    return _as


def test_user_cannot_force_transcode_mode(as_role, fake_pipeline, fake_executor):
    parser = fake_pipeline(TRANSCODE)
    c = as_role("user")
    resp = c.post("/web/command/execute", data={"command": "list movies", "mode": "transcode"})
    assert resp.status_code == 200
    assert "power user or admin" in resp.text
    fake_executor.execute.assert_not_called()
    parser.parse.assert_not_called()


def test_user_cannot_run_llm_parsed_transcode(as_role, fake_pipeline, fake_executor):
    fake_pipeline(TRANSCODE)
    c = as_role("user")
    resp = c.post("/web/command/execute", data={"command": "convert heat to h265"})
    assert "power user or admin" in resp.text
    fake_executor.execute.assert_not_called()


def test_power_user_can_transcode(as_role, fake_pipeline, fake_executor):
    fake_pipeline(TRANSCODE)
    c = as_role("power_user")
    c.post("/web/command/execute", data={"command": "heat", "mode": "transcode"})
    fake_executor.execute.assert_awaited_once()
    assert fake_executor.execute.await_args.args[0].action == ActionType.TRANSCODE


def test_api_user_role_cannot_transcode(app, client):
    from arrmate.auth.dependencies import get_api_user
    from arrmate.interfaces.api import app as api_mod

    app.dependency_overrides[get_api_user] = lambda: {
        "user_id": "u", "username": "u", "role": "user", "token_id": "t"
    }
    parser = MagicMock(parse=AsyncMock(return_value=TRANSCODE))
    engine = MagicMock(
        enrich=AsyncMock(return_value=TRANSCODE), validate=MagicMock(return_value=[])
    )
    executor = MagicMock(execute=AsyncMock())
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(api_mod, "parser", parser)
        mp.setattr(api_mod, "engine", engine)
        mp.setattr(api_mod, "executor", executor)
        resp = client.post("/api/v1/execute", json={"command": "transcode heat"})
    assert resp.status_code == 403
    executor.execute.assert_not_called()


def test_cancel_requires_power_user(as_role):
    from arrmate.clients import transcoder

    job_id = transcoder.create_job([], media_type="movie")
    c = as_role("user")
    resp = c.post(f"/web/transcode/cancel/{job_id}")
    assert resp.status_code == 403
    assert transcoder.get_job(job_id)["cancelled"] is False


def test_status_requires_power_user(as_role):
    c = as_role("user")
    assert c.get("/web/transcode/status").status_code == 403


def test_cancel_allowed_for_power_user(as_role):
    from arrmate.clients import transcoder

    job_id = transcoder.create_job([], media_type="movie")
    c = as_role("power_user")
    assert c.post(f"/web/transcode/cancel/{job_id}").status_code == 200
    assert transcoder.get_job(job_id)["cancelled"] is True


async def test_executor_refuses_without_allowed_roots(monkeypatch):
    from arrmate.core import executor as ex_mod

    monkeypatch.setattr(settings, "transcode_allowed_roots", [])
    scan = AsyncMock()
    monkeypatch.setattr(ex_mod, "scan_for_transcode", scan)
    result = await ex_mod.Executor()._execute_transcode(TRANSCODE)
    assert result.success is False
    assert "TRANSCODE_ALLOWED_ROOTS" in result.message
    scan.assert_not_called()


async def test_executor_drops_files_outside_roots(monkeypatch, tmp_path):
    from arrmate.core import executor as ex_mod

    media = tmp_path / "media"
    media.mkdir()
    monkeypatch.setattr(settings, "transcode_allowed_roots", [str(media)])
    monkeypatch.setattr(ex_mod, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(ex_mod, "scan_for_transcode", AsyncMock(return_value=[
        {"title": "x", "path": str(tmp_path / "elsewhere" / "x.mkv"), "size": 1},
    ]))
    created = MagicMock()
    monkeypatch.setattr(ex_mod, "create_job", created)
    result = await ex_mod.Executor()._execute_transcode(TRANSCODE)
    assert result.success is False
    created.assert_not_called()


@pytest.mark.parametrize("raw, expected", [
    ("/movies,/tv", ["/movies", "/tv"]),
    (" /movies , ", ["/movies"]),
    ('["/movies", "/tv"]', ["/movies", "/tv"]),
    ("", []),
])
def test_allowed_roots_env_parsing(monkeypatch, raw, expected):
    monkeypatch.setenv("TRANSCODE_ALLOWED_ROOTS", raw)
    assert Settings(_env_file=None).transcode_allowed_roots == expected


@pytest.mark.parametrize("method, path", [
    ("get", "/web/downloads/status"),
    ("post", "/web/downloads/speed"),
])
def test_download_manager_partials_require_power_user(as_role, method, path):
    """The /web/downloads page is power-user only; its partials must be too."""
    c = as_role("user")
    resp = getattr(c, method)(path, **({"data": {"manager": "sabnzbd", "speed": "0"}}
                                        if method == "post" else {}))
    assert resp.status_code == 403
