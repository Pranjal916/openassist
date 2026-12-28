"""The layout row hostd sends the rooms broker is `contracts/room-secret-layout.schema.json`, on
both sides of the hop.
"""

from __future__ import annotations

import json

import pytest

from core.plugins.domain.secret import SecretKind
from core.workload import layout
from core.workload.spec import ENV_NAME, SECRET_NAME
from tests.contract.schema_oracle import check, load
from tests.hostd.test_room_secret_kinds import SCOPES, ask, connect, google  # noqa: F401 - harness
from tests.plugins.store_room import held, world  # noqa: F401 - fixtures
from tests.rooms.test_room_secrets_route import gateway  # noqa: F401 - harness

pytestmark = pytest.mark.anonymous

SCHEMA = "room-secret-layout.schema.json"
TOKEN_ROW = {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN", "path": "/run/secrets/token", "template": "raw"}
GOOGLE_ROW = {"name": "google", "kind": "oauth", "service": "google", "scopes": SCOPES, "path": "/tmp/creds/{{account}}.json",
              "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}


def test_every_row_hostd_sends_for_a_spec_is_the_contracts_and_reads_back_whole(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google", "widgets-token"], secrets=[GOOGLE_ROW, TOKEN_ROW])
    connect()

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200
    rows = reply.json()["layout"]
    assert len(rows) == 2
    for row in rows:
        assert check(row, SCHEMA) == [], row
        assert layout.Place.from_dict(row).to_dict() == row
    assert {row["name"] for row in rows} == {"google", "widgets-token"}
    assert "service" not in json.dumps(rows) and "scopes" not in json.dumps(rows), "the service and scopes are the card's, not the room's"


def test_the_readers_grammar_is_the_schemas():
    schema = load(SCHEMA)
    row = schema["properties"]
    assert schema["additionalProperties"] is False and schema["required"] == ["name", "kind"]
    assert set(row) == {"name", "kind", "var", "path", "template"}
    assert row["kind"]["enum"] == list(layout.KINDS) == [kind.value for kind in SecretKind]
    assert f"^{SECRET_NAME.pattern}$" == row["name"]["pattern"] and f"^{ENV_NAME.pattern}$" == row["var"]["pattern"]
    assert f"^{layout.PATH}$" == row["path"]["pattern"] and layout.MAX_TEMPLATE == row["template"]["maxLength"]


def row(**change) -> dict:
    return {"name": "t", "kind": "token", **change}


REFUSED_BY_BOTH = {
    "no name": {"kind": "token"}, "no kind": {"name": "t"}, "an unknown kind": row(kind="cookie"), "a name that is a value": row(name="ghp_" + "AbC123" * 6),
    "an upper-case name": row(name="T"), "a variable with a space": row(var="A B"), "a path outside the two directories": row(path="/etc/shadow"),
    "a path beside a directory's name": row(path="/tmpx/t"), "a template with no path": row(template="raw"),
    "a template over the limit": row(path="/tmp/t", template="x" * 4097), "an extra key": row(note="x"), "a service": row(service="google"),
    "scopes": row(scopes=["a"]), "a value in place of a text": row(var=7),
}


@pytest.mark.parametrize("why", REFUSED_BY_BOTH)
def test_a_row_the_schema_refuses_the_reader_refuses(why):
    assert check(REFUSED_BY_BOTH[why], SCHEMA), why
    with pytest.raises(ValueError):
        layout.Place.from_dict(REFUSED_BY_BOTH[why])


REFUSED_BY_THE_READER = {
    "a path that climbs": row(path="/tmp/a/../../etc/x"), "a path that is not plain": row(path="/tmp/./x"),
    "a proxy setting as the variable": row(var="HTTPS_PROXY"), "a template that is not json": row(path="/tmp/t", template="not json"),
    "a placeholder that is not the kinds": row(path="/tmp/t", template='{"a": "{{account}}"}'), "an account in a token's path": row(path="/tmp/{{account}}"),
}


@pytest.mark.parametrize("why", REFUSED_BY_THE_READER)
def test_what_a_schema_cannot_say_the_reader_does(why):
    assert check(REFUSED_BY_THE_READER[why], SCHEMA) == [], "the schema was meant to take this and leave it to the reader"
    with pytest.raises(ValueError):
        layout.Place.from_dict(REFUSED_BY_THE_READER[why])
