"""Regression tests for M5: delete confirmation re-ran the LLM on free text."""
import re
import time

import pytest

from arrmate.core.models import ActionType, Intent, MediaType
from arrmate.interfaces.web import routes

DELETE_HEAT = Intent(
    action=ActionType.DELETE, media_type=MediaType.MOVIE, title="Heat", item_id=101
)
DELETE_OTHER = Intent(
    action=ActionType.DELETE, media_type=MediaType.MOVIE, title="Heat 2", item_id=999
)


@pytest.fixture
def admin(client, user_factory, login_as):
    u = user_factory("root", "root-password-1", role="admin")
    login_as("root", "root-password-1")
    return u


def _confirm_token(html: str) -> str:
    m = re.search(r'name="confirm_token" value="([^"]+)"', html)
    assert m, "confirm form must carry a signed confirm_token"
    return m.group(1)


def test_confirm_executes_signed_intent_without_reparsing(
    client, admin, fake_pipeline, fake_executor
):
    parser = fake_pipeline(DELETE_HEAT)
    first = client.post("/web/command/execute", data={"command": "delete heat"})
    assert "Confirm Deletion" in first.text
    fake_executor.execute.assert_not_called()
    token = _confirm_token(first.text)

    # If the LLM were consulted again it would now resolve a different item.
    fake_pipeline(DELETE_OTHER)
    second = client.post(
        "/web/command/execute",
        data={"command": "delete heat", "confirmed": "true", "confirm_token": token},
    )
    assert second.status_code == 200
    fake_executor.execute.assert_awaited_once()
    executed = fake_executor.execute.await_args.args[0]
    assert executed.item_id == 101 and executed.title == "Heat"
    assert parser.parse.await_count == 1


def test_confirmed_without_token_deletes_nothing(client, admin, fake_pipeline, fake_executor):
    fake_pipeline(DELETE_HEAT)
    resp = client.post(
        "/web/command/execute", data={"command": "delete heat", "confirmed": "true"}
    )
    assert "expired or is invalid" in resp.text
    fake_executor.execute.assert_not_called()


def test_tampered_token_rejected(client, admin, fake_pipeline, fake_executor):
    fake_pipeline(DELETE_HEAT)
    token = _confirm_token(client.post("/web/command/execute", data={"command": "x"}).text)
    bad = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    resp = client.post(
        "/web/command/execute", data={"command": "x", "confirmed": "true", "confirm_token": bad}
    )
    assert "expired or is invalid" in resp.text
    fake_executor.execute.assert_not_called()


def test_token_is_single_use(client, admin, fake_pipeline, fake_executor):
    fake_pipeline(DELETE_HEAT)
    token = _confirm_token(client.post("/web/command/execute", data={"command": "x"}).text)
    data = {"command": "x", "confirmed": "true", "confirm_token": token}
    client.post("/web/command/execute", data=data)
    resp = client.post("/web/command/execute", data=data)
    assert "expired or is invalid" in resp.text
    assert fake_executor.execute.await_count == 1


def test_token_bound_to_user(admin):
    token = routes._sign_delete_intent(DELETE_HEAT, admin["id"])
    assert routes._load_delete_intent(token, "someone-else") is None


def test_token_expires(admin, monkeypatch):
    token = routes._sign_delete_intent(DELETE_HEAT, admin["id"])
    real_time = time.time
    monkeypatch.setattr(time, "time", lambda: real_time() + routes._DELETE_CONFIRM_MAX_AGE + 5)
    assert routes._load_delete_intent(token, admin["id"]) is None


def test_non_delete_intent_token_rejected(admin):
    search = Intent(action=ActionType.SEARCH, media_type=MediaType.MOVIE, title="Heat")
    token = routes._sign_delete_intent(search, admin["id"])
    assert routes._load_delete_intent(token, admin["id"]) is None
