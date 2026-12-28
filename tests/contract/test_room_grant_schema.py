"""The grant hostd hands a room for an `oauth` secret is `contracts/room-oauth-grant.schema.json`,
on both sides of the hop.
"""

from __future__ import annotations

import json

import pytest

from core.workload import layout
from core.workload.spec import Refused
from tests.contract.schema_oracle import check, load
from tests.hostd.test_room_secret_kinds import ACCOUNT, REFRESH, SCOPES, ask, connect, google  # noqa: F401 - harness
from tests.plugins.store_room import held, world  # noqa: F401 - fixtures
from tests.rooms.test_room_secrets_route import gateway  # noqa: F401 - harness
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

SCHEMA = "room-oauth-grant.schema.json"
GRANT = {"access_token": "ya29.fixture-token-not-real", "scopes": ["gmail.readonly"], "account": ACCOUNT,
         "expiry": "2031-01-02T03:04:05"}
PLACE = layout.Place("google", "oauth", path="/tmp/creds/{{account}}.json", template='{"token": "{{token}}", "expiry": "{{expiry}}"}')


def edited(**change) -> dict:
    return {**GRANT, **change}


def without(key: str) -> dict:
    return {k: v for k, v in GRANT.items() if k != key}


def rendered(grant: object) -> dict[str, str]:
    return {f.path: f.content for f in layout.render([PLACE], {"google": json.dumps(grant)}, {}).files}


@attack("rt-43")
def test_what_hostd_writes_for_a_minted_token_is_the_contracts_and_the_renderer_reads_exactly_it(gateway, world, held, google):  # noqa: F811
    room = world.install(secret_names=["google"])
    connect()

    reply = ask(gateway, room, 1)

    assert reply.status_code == 200
    grant = json.loads(reply.json()["secrets"]["google"])
    assert check(grant, SCHEMA) == [] and set(grant) == layout.GRANT_KEYS and grant["scopes"] == SCOPES
    ((path, content),) = rendered(grant).items()
    assert path == f"/tmp/creds/{ACCOUNT}.json" and json.loads(content) == {"token": grant["access_token"], "expiry": grant["expiry"]}
    assert REFRESH not in reply.text


def test_the_renderer_keys_and_expiry_are_the_schemas():
    schema = load(SCHEMA)
    assert set(schema["properties"]) == layout.GRANT_KEYS == set(schema["required"])
    assert schema["additionalProperties"] is False
    assert f"^{layout.EXPIRY}$" == schema["properties"]["expiry"]["pattern"]


@pytest.mark.parametrize("grant", [GRANT, edited(account=""), edited(scopes=[]), edited(account="o@example.test"),
                                   edited(expiry="2031-01-02T03:04:05Z")])
def test_a_grant_the_schema_takes_the_renderer_takes(grant):
    assert check(grant, SCHEMA) == []
    layout.render([layout.Place("google", "oauth")], {"google": json.dumps(grant)}, {})


REFUSALS = {
    "no access token": without("access_token"), "no scopes": without("scopes"), "no account": without("account"),
    "no expiry": without("expiry"), "an empty access token": edited(access_token=""), "an access token that is not text": edited(access_token=7),
    "scopes that are one string": edited(scopes="gmail.readonly"), "a scope that is not text": edited(scopes=["gmail.readonly", 1]),
    "an account that is not text": edited(account=None), "an expiry that is not text": edited(expiry=1787000000),
    "an expiry with a lower-case z": edited(expiry="2031-01-02T03:04:05z"), "an expiry with an offset": edited(expiry="2031-01-02T03:04:05+00:00"),
    "an expiry with no time": edited(expiry="2031-01-02"), "the refresh token beside the rest": edited(refresh_token=REFRESH),
    "the OAuth client beside the rest": edited(client_id="a-client", client_secret="its-secret"), "an extra key of any kind": edited(note="x"),
}


@pytest.mark.parametrize("why", REFUSALS)
def test_a_document_the_schema_refuses_the_renderer_refuses_and_names_no_value(why):
    grant = REFUSALS[why]
    assert check(grant, SCHEMA), why
    with pytest.raises(Refused) as refused:
        rendered(grant)
    assert "google" in str(refused.value) and REFRESH not in str(refused.value) and "ya29" not in str(refused.value)


@pytest.mark.parametrize("answer", ["a typed token, not a grant", "[]", "null", "7", '"ya29.text"', "{"])
def test_an_answer_that_is_not_a_document_is_refused_too(answer):
    with pytest.raises(Refused, match="google"):
        layout.render([PLACE], {"google": answer}, {})
