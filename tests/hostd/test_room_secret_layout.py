"""hostd sends a room the layout of its secrets, from the spec the ticket is on, and refuses a spec that misnames a kind.

Custody stays with hostd, by name. The spec says how each secret is laid out in the room (`WorkloadSpec.secrets`, sealed with the spec,
so it is under the digest the ticket is on); the vault says what the name is. A spec that calls a typed entry an `oauth` secret, or a
consent a `token`, has misread the vault, and the start refuses before a value is read or a token is minted.

The harness is `test_room_secret_kinds.py`'s: the product's route, encrypted store and custody trail, over the plugin store of
`tests/plugins/store_room.py`, with Google's token endpoint stood in for. Synthetic identifiers throughout.
"""

from __future__ import annotations

import json

import pytest

from tests.hostd.test_room_secret_kinds import ACCOUNT, SCOPES, ask, connect, google, no_long_lived_value, trail  # noqa: F401 - harness
from tests.plugins.store_room import VALUES, held, world  # noqa: F401 - fixtures
from tests.rooms.test_room_secrets_route import body, client, gateway, mint, post, rows, stack, vault  # noqa: F401 - harness
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

TOKEN_ROW = {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"}
GOOGLE_ROW = {"name": "google", "kind": "oauth", "service": "google", "scopes": SCOPES,
              "path": "/tmp/creds/{{account}}.json", "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}
GOOGLE_PLACE = {"name": "google", "kind": "oauth", "path": "/tmp/creds/{{account}}.json",
                "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}


def outcome() -> str:
    return [r["outcome"] for r in rows() if r["action"] == "room_secret"][-1]


def test_the_reply_carries_the_layout_of_the_specs_rows_and_no_value_beside_it(gateway, world, held):  # noqa: F811
    room = world.install(secrets=[TOKEN_ROW])

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200
    assert reply.json() == {"secrets": {"widgets-token": VALUES["widgets-token"]}, "tools": ["get_me", "create_issue"],
                            "layout": [{"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"}]}
    assert VALUES["widgets-token"] not in json.dumps(reply.json()["layout"])


def test_a_spec_with_no_rows_gets_no_layout_and_the_room_the_default_one(gateway, world, held):  # noqa: F811
    reply = ask(gateway, world.install(), 1)

    assert reply.status_code == 200 and "layout" not in reply.json()


@attack("rt-43")
def test_an_oauth_row_is_sent_as_the_place_the_token_is_written_and_the_grant_with_no_long_lived_value(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"], secrets=[GOOGLE_ROW])
    connect()

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200 and reply.json()["layout"] == [GOOGLE_PLACE], "the service and scopes are the card's, not the room's"
    grant = json.loads(reply.json()["secrets"]["google"])
    assert sorted(grant) == ["access_token", "account", "expiry", "scopes"] and grant["account"] == ACCOUNT and grant["scopes"] == SCOPES
    assert no_long_lived_value(reply.text) and no_long_lived_value(trail())


@attack("rt-43")
def test_a_spec_that_calls_a_typed_entry_an_oauth_secret_is_refused_before_any_value_is_read(gateway, world, held, google):  # noqa: F811
    room = world.install(secrets=[{"name": "widgets-token", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly"]}])
    connect()
    before = list(held)         # the grant above read its entry back

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409 and "widgets-token" in reply.text and VALUES["widgets-token"] not in reply.text
    assert "oauth" in reply.text and "token" in reply.text, "the refusal says what each side called it"
    assert held == before and google.calls == [], "a value was read, or a token minted, for a spec that misnamed it"
    assert outcome().startswith("refused: ")
    # Control: the same name declared as the token it is.
    assert ask(gateway, world.install(secrets=[TOKEN_ROW]), 2).status_code == 200


@attack("rt-43")
def test_a_spec_that_calls_a_consent_a_token_is_refused_and_google_is_not_asked(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"], secrets=[{"name": "google", "kind": "token", "path": "/tmp/g"}])
    connect()
    before = list(held)

    reply = ask(gateway, room, 1)

    assert reply.status_code == 409 and held == before and google.calls == []
    assert no_long_lived_value(reply.text) and outcome().startswith("refused: ")
    assert ask(gateway, world.install(secret_names=["google"], secrets=[GOOGLE_ROW]), 2).status_code == 200


def test_a_row_changed_in_the_store_is_another_room_and_the_old_ticket_buys_nothing(gateway, world, held):  # noqa: F811
    before = world.install(secrets=[TOKEN_ROW])
    after = world.install(secrets=[{**TOKEN_ROW, "path": "/tmp/elsewhere"}])
    assert before.spec.spec_digest != after.spec.spec_digest

    names = after.spec.secret_names
    digest = before.spec.spec_digest
    stale = post(client(), body(mint(gateway, digest, names, "t1"), digest, names, "widgets"), room=f"{1:016x}")

    assert stale.status_code == 403 and VALUES["widgets-token"] not in stale.text and held == []
    assert ask(gateway, after, 2).json()["layout"] == [{"name": "widgets-token", "kind": "token", "path": "/tmp/elsewhere",
                                                         "var": "WIDGETS_TOKEN"}]
