"""A turn's capability is checked with the sentinel on every request. With the sentinel down that check has no answer, and the refusal says so: a 503 tagged as the guard's
absence, not the 401 "bad or missing bearer token" of a pass that was looked at and found wrong."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.security import turn as turn_mod
from hostd.routes import forward as forward_route
from hostd.server import GUARD_DOWN_SAYS, create_app

pytestmark = pytest.mark.anonymous

FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return TestClient(create_app(token=FULL, engine_token="engine-token-not-a-real-secret"))


def _asked(client):
    return client.get("/v1/providers", headers={"Authorization": f"Bearer {CAPABILITY}"})


def test_a_sentinel_that_cannot_be_asked_is_a_503_that_says_the_guard_is_away(client, monkeypatch):
    def down(token, **_):
        raise turn_mod.GuardUnreachable("the sentinel did not answer")

    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", down)
    answer = _asked(client)
    assert answer.status_code == 503
    assert answer.json() == {"detail": GUARD_DOWN_SAYS} and "sentinel" in GUARD_DOWN_SAYS
    assert answer.headers[forward_route.REFUSED_BY_HEADER] == "hostd" and answer.headers[forward_route.GUARD_DOWN_HEADER] == "1"


def test_a_sentinel_that_says_no_is_still_the_401_of_a_bad_bearer(client, monkeypatch):
    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", lambda token, **_: (False, "", "", "", None))
    answer = _asked(client)
    assert answer.status_code == 401 and answer.json() == {"detail": "bad or missing bearer token"}
    assert forward_route.GUARD_DOWN_HEADER not in answer.headers


def test_the_check_reads_no_answer_as_unreachable_and_a_refusal_as_no(monkeypatch):
    """Every answer the sentinel gives carries its `version`; `{}` is what `_post` returns when nothing answered."""
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    with pytest.raises(turn_mod.GuardUnreachable):
        turn_mod.who_holds_turn("cap")
    assert turn_mod.check_turn("cap") == (False, ""), "a door that asks only whether it is live reads an absent sentinel as not live"
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"version": 5, "ok": False})
    assert turn_mod.who_holds_turn("cap")[0] is False
