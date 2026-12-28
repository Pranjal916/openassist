"""The Test route against a REAL sign-in (`POST /plugins/{name}/tools/{tool}/test`)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.api.test_account import PASSWORD, _no_state_outlives_a_test  # noqa: F401  (the fixture)
from tests.api.test_plugin_tool_test_route import TOKEN, TURN, URL, broker, db, sentinel, turns  # noqa: F401  (the fixtures)
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.tools.test_watchread import words

SAME = {"Origin": "http://testserver"}


@pytest.fixture
def signed_in(db, credentials_process):  # noqa: F811
    door = TestClient(create_app(db))
    assert door.post("/api/v1/setup", json={"username": "owner", "password": PASSWORD}).status_code == 200
    answer = door.post("/api/v1/login", json={"username": "owner", "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    return door.app, dict(answer.cookies)


def _ask(signed_in, headers):
    app, cookies = signed_in
    return TestClient(app, cookies=cookies).post(URL.format(tool="get_me"), json={"args": {}}, headers={"Authorization": "", **headers})


def test_the_owners_signed_in_browser_runs_a_test(signed_in, broker, turns):  # noqa: F811
    broker.answers = [words("hi")]
    reply = _ask(signed_in, SAME)
    assert reply.status_code == 200 and reply.json()["outcome"] == "worked", reply.text
    assert len(turns.begun) == 1


@pytest.mark.parametrize("headers, status", [
    ({}, 403), ({"Origin": "http://elsewhere.example"}, 403), ({"Origin": "null"}, 403), ({"Sec-Fetch-Site": "cross-site"}, 403),
    ({**SAME, "Authorization": f"Bearer {TOKEN}"}, 403), ({**SAME, "Authorization": f"Bearer {TURN}"}, 403),
    ({**SAME, "Authorization": "Bearer junk"}, 403),
], ids=["no origin", "another origin", "origin null", "cross-site", "the owner's bearer beside it", "a turn beside it", "junk beside it"])
def test_the_cookie_without_this_pages_origin_or_with_a_bearer_beside_it_starts_nothing(signed_in, broker, turns, headers, status):  # noqa: F811
    assert _ask(signed_in, headers).status_code == status
    assert turns.begun == [] and broker.seen == []
