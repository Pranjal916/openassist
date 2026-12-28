"""A stored grant reads as "reconnect" only when it is below the manifest's floor or wider than its card; short of the card but at the
floor it is connected and limited.

Google's consent screen lets the owner untick scopes, and a refresh token cannot be widened in place. A grant that holds the floor
(`required`) is kept as it is, with `limited` and the `not_granted` scopes named, and the tools that need one are off; a grant without
the floor, or with a scope the card never showed, is asked for again. hostd's status poll is the one place that sees both the sealed
grant and the manifest, so it says so, once per connector and with no secret in it.

Driven through a real in-process hostd on a temp vault, as `test_connect_status_custody.py` does.
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from core.security import vault
from hostd import server
from hostd.routes import connectors as connectors_mod

TOKEN = "connector-scopes-token-not-a-real-secret"
REFRESH = "1//refresh-VALUE-THAT-MUST-NEVER-LEAVE"
READONLY = "https://www.googleapis.com/auth/gmail.readonly"
COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR = "https://www.googleapis.com/auth/calendar.readonly"
EVERY = [READONLY, COMPOSE, SEND, CALENDAR]

pytestmark = pytest.mark.anonymous   # each request below carries the bearer it means to


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token="engine-token-not-a-real-secret"),
                     raise_server_exceptions=False)
    vault.named("", "", "")


def _connect(scopes: list[str], **more) -> None:
    connectors_mod.store_token("google", {
        "refresh_token": REFRESH, "access_token": "ya29.VALUE-THAT-MUST-NEVER-LEAVE",
        "expires_at": time.time() + 3600, "scopes": scopes,
        "connected_ms": 1787000000000, "account": "owner@example.test", **more})


def _google(client) -> dict:
    answer = client.get("/v1/connect/status", headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 200, answer.text
    blob = json.dumps(answer.json())
    assert REFRESH not in blob and "ya29" not in blob, "a status answer carried a credential"
    return answer.json()["connectors"]["google"]


def test_a_grant_below_the_floor_reads_reconnect(client):
    """`gmail.readonly` is the floor (the manifest's `required`): a grant without it is no use to the plugin, so it is asked for again."""
    _connect([COMPOSE, SEND, CALENDAR])

    seen = _google(client)

    assert seen["connected"] is True, "the grant still works for what it has; it is not disconnected"
    assert seen["reconnect"] is True
    assert seen["missing_scopes"] == [READONLY]
    assert "reconnect" in seen["says"].lower() and "gmail.readonly" in seen["says"]
    assert seen["scopes"] == [COMPOSE, SEND, CALENDAR], "the grant is reported as it is stored"
    assert "limited" not in seen


def test_a_grant_at_the_floor_but_short_of_the_card_is_connected_and_limited_not_reconnect(client):
    """The owner unticked send, draft and calendar on Google's screen. What they granted is kept; what is missing is named."""
    _connect([READONLY])

    seen = _google(client)

    assert seen["connected"] is True and seen["limited"] is True
    assert "reconnect" not in seen and "missing_scopes" not in seen
    assert seen["not_granted"] == [COMPOSE, SEND, CALENDAR]
    assert seen["scopes"] == [READONLY]
    assert "gmail.send" in seen["says"] and seen["says"].startswith("Limited")


def test_the_status_carries_what_the_sign_in_asked_for_when_it_was_recorded_and_not_otherwise(client):
    """Scope names, never a value: the page compares them with what Google granted to tell the owner's choice from a grant cut short."""
    _connect([READONLY, CALENDAR], asked=[READONLY, CALENDAR])
    seen = _google(client)
    assert seen["limited"] is True and seen["asked"] == [READONLY, CALENDAR]
    _connect([READONLY, CALENDAR])                                  # a bundle stored before `asked` was recorded
    assert "asked" not in _google(client)
    _connect([READONLY], asked="not a list")
    assert "asked" not in _google(client)


def test_a_grant_with_every_scope_the_manifest_asks_for_says_nothing_of_reconnect_or_limits(client):
    _connect(EVERY)

    seen = _google(client)

    assert seen["connected"] is True
    assert not {"reconnect", "missing_scopes", "says", "limited", "not_granted"} & seen.keys()


def test_a_grant_wider_than_the_card_reads_reconnect_whatever_it_holds_of_the_card(client):
    """The wall the partial grant does not lower: a scope the card never showed is a reason to ask again."""
    _connect([*EVERY, "https://www.googleapis.com/auth/drive.readonly"])

    seen = _google(client)

    assert seen["reconnect"] is True and "drive.readonly" in seen["says"]
    assert "limited" not in seen


def test_reconnecting_clears_it_and_a_widened_manifest_is_noticed_without_a_new_grant(client, monkeypatch, tmp_path):
    """The answer is worked out against the manifest as it is now, not the one the cache learned the grant under."""
    _connect([COMPOSE])
    assert _google(client)["reconnect"] is True

    _connect(EVERY)                                                 # the owner reconnected
    assert not {"reconnect", "limited"} & _google(client).keys()

    from core.plugins.connectors import manifest as consent
    narrower = tmp_path / "manifests"
    narrower.mkdir()
    raw = json.loads((consent.manifest_dir() / "google.json").read_text(encoding="utf-8"))
    raw["scopes"] = [*EVERY, "https://www.googleapis.com/auth/gmail.labels"]
    (narrower / "google.json").write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(consent, "manifest_dir", lambda: narrower)  # a later release asks for one more

    seen = _google(client)
    assert seen["not_granted"] == ["https://www.googleapis.com/auth/gmail.labels"] and "reconnect" not in seen


def test_a_connector_nobody_connected_is_not_asked_to_reconnect(client):
    answer = client.get("/v1/connect/status", headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.json()["connectors"]["google"] == {"connected": False, "client_configured": False}


def test_a_name_with_no_consent_manifest_has_no_scopes_to_be_short_of(client):
    assert connectors_mod.asked_scopes("no-such-connector") == ()
    assert connectors_mod.asked_scopes("google") == tuple(EVERY)


def test_the_floor_is_the_manifests_required_and_the_whole_card_when_it_names_none(tmp_path, monkeypatch):
    assert connectors_mod.required_scopes("google") == (READONLY,)
    assert connectors_mod.required_scopes("no-such-connector") == ()
    from core.plugins.connectors import manifest as consent
    plain = tmp_path / "manifests"
    plain.mkdir()
    (plain / "acme.json").write_text(json.dumps({"scopes": ["a", "b"]}), encoding="utf-8")
    (plain / "odd.json").write_text(json.dumps({"scopes": ["a", "b"], "required": ["z"]}), encoding="utf-8")
    monkeypatch.setattr(consent, "manifest_dir", lambda: plain)
    assert connectors_mod.required_scopes("acme") == ("a", "b"), "no floor named: every scope of the card is the floor"
    assert connectors_mod.required_scopes("odd") == ("a", "b"), "a floor that is not of the card is no floor"
