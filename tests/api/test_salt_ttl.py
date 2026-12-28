"""Another process stops honouring a cookie within SALT_TTL_S of a password change: the cached session salt expires."""

from __future__ import annotations

import time

import pytest

from core.security import account as account_mod
from core.views.surfaces import ui as ui_mod

BEARER = "a-bearer-not-a-real-secret"


@pytest.fixture
def credentials(monkeypatch):
    """The credentials process, as a dict whose salt the test can flip; the cache starts empty."""
    held = {"exists": True, "username": "owner", "session_salt": "A", "updated": 1}
    monkeypatch.setattr(account_mod.hostd_client, "account_status", lambda: dict(held))
    monkeypatch.setattr(account_mod, "_CACHED", None)
    return held


def _age_the_cache() -> None:
    stamped, answer = account_mod._CACHED
    account_mod._CACHED = (stamped - account_mod.SALT_TTL_S - 1, answer)


def test_the_bound_is_ten_seconds_or_less():
    assert 0 < account_mod.SALT_TTL_S <= 10


def test_a_changed_salt_is_read_only_after_the_cached_answer_has_aged_past_the_ttl(credentials):
    assert account_mod.session_salt() == "A"
    credentials["session_salt"] = "B"
    assert account_mod.session_salt() == "A", "the control: a young cache still serves the old salt"
    _age_the_cache()
    assert account_mod.session_salt() == "B"


def test_a_cookie_minted_under_the_old_salt_stops_passing_once_the_cache_ages(credentials):
    now = int(time.time())
    cookie = ui_mod.mint_session(account_mod.session_key(BEARER), now=now)
    assert ui_mod.session_is_valid(cookie, account_mod.session_key(BEARER), now=now)
    credentials["session_salt"] = "B"
    assert ui_mod.session_is_valid(cookie, account_mod.session_key(BEARER), now=now), 'the control'
    _age_the_cache()
    assert not ui_mod.session_is_valid(cookie, account_mod.session_key(BEARER), now=now)
