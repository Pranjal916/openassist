"""A page on another site cannot spend the owner's sign-in attempts."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import account as account_route
from core.security import account as account_mod

PASSWORD = "a password long enough"
OTHER = "another password entirely"
BRIDGE = ("172.18.0.1", 51000)
OURS = {"Origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _no_state_outlives_a_test(monkeypatch, tmp_path):
    """The failure counter and the salt cache are module state, and the vault is the suite's shared directory."""
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "vault"))
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()
    yield
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()


@pytest.fixture
def door(db_conn, credentials_process):
    """The door as Docker presents it: one bridge address for everybody, owner's account made."""
    app = create_app(None)
    made = TestClient(app, client=BRIDGE).post(
        "/api/v1/setup", headers=OURS, json={"username": "robin", "password": PASSWORD})
    assert made.status_code == 200, made.text
    return TestClient(app, client=BRIDGE)


def _as_a_browser(client: TestClient, headers: dict, password: str = OTHER):
    """A sign-in carrying no bearer and exactly the headers a browser would add."""
    return client.post("/api/v1/login", headers={"Authorization": "", **headers},
                       json={"username": "robin", "password": password})


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},
    {"Origin": "http://testserver:9999"},
    {"Origin": "null"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Origin": "http://evil.example", "Sec-Fetch-Site": "same-origin"},
])
def test_a_foreign_pages_wrong_password_is_refused_and_counts_for_nothing(door, headers):
    refused = _as_a_browser(door, headers)
    assert refused.status_code == 403, refused.text
    # THE COUNTER ITSELF, and not only the answer: a refusal that had already recorded the
    # failure would still be a 403 and would still lock the owner out five posts later.
    assert account_route._FAILURES == {}


def test_a_burst_of_foreign_posts_does_not_lock_the_owner_out(door):
    for _ in range(12):
        assert _as_a_browser(door, {"Origin": "http://evil.example"}).status_code == 403
    assert account_route._FAILURES == {}

    owner = _as_a_browser(door, OURS, password=PASSWORD)
    assert owner.status_code == 200, owner.text
    assert "set-cookie" in {k.lower() for k in owner.headers}


def test_a_same_origin_wrong_password_still_counts_toward_the_lockout(door):
    for _ in range(5):
        assert _as_a_browser(door, OURS).status_code == 401

    locked = _as_a_browser(door, OURS, password=PASSWORD)
    assert locked.status_code == 429, locked.text


def test_a_foreign_post_does_not_ease_a_lockout_the_owners_own_failures_began(door):
    """The refusal sits in front of the counter, not instead of it."""
    for _ in range(5):
        _as_a_browser(door, OURS)
    assert _as_a_browser(door, {"Origin": "http://evil.example"}).status_code == 403
    assert _as_a_browser(door, OURS, password=PASSWORD).status_code == 429


def test_the_sign_in_page_form_proves_itself_by_fetch_metadata(door):
    """A form navigation may carry no `Origin`; `same_origin` admits `Sec-Fetch-Site: same-origin` in its place."""
    opened = door.post("/api/v1/login", follow_redirects=False,
                       headers={"Authorization": "", "Sec-Fetch-Site": "same-origin"},
                       data={"username": "robin", "password": PASSWORD})
    assert opened.status_code == 303, opened.text
    assert opened.headers["location"] == "/app"


def test_a_caller_that_says_nothing_about_where_it_came_from_is_refused_as_setup_refuses_it(
        door):
    """Neither header and no bearer is no browser at all, and every other route that takes a cookie refuses it."""
    refused = _as_a_browser(door, {})
    assert refused.status_code == 403, refused.text
    assert account_route._FAILURES == {}


def test_the_bearer_signs_in_without_an_origin_as_it_does_everywhere_else(door):
    """The bearer is what a non-browser caller holds, and a foreign page cannot send it."""
    with_it = door.post("/api/v1/login",
                        json={"username": "robin", "password": PASSWORD})
    assert with_it.status_code == 200, with_it.text


def test_a_foreign_first_run_post_does_not_touch_its_counter_either(
        db_conn, credentials_process):
    """`/setup` already refuses before its counter; this pins the property the login fix needs to have too."""
    client = TestClient(create_app(None), client=BRIDGE)
    refused = client.post("/api/v1/setup",
                          headers={"Authorization": "", "Origin": "http://evil.example"},
                          data={"username": "robin", "password": PASSWORD, "confirm": OTHER})
    assert refused.status_code == 403, refused.text
    assert account_route._FAILURES == {}
