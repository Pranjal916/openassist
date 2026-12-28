"""A secret the owner typed is handed to a room as a file and nowhere else.

The writer is `PUT /v1/vault/secret/{name}`, which holds the value in the room-secret mount of hostd's vault, the one mount a room
start reads (`hostd/routes/roomsecrets.py`). Nothing here adds a second lending path: the value leaves by the rooms broker's
ticketed route for a room whose accepted spec names it, the broker's adapter reads that reply, and the broker's renderer
(`core.workload.layout.render`) makes the files. A fake stands in for the sentinel's gateway; the routes, the encrypted store, the
custody trail, the plugin store and the renderer are the product's own. Synthetic values throughout.

What holds: the value is in one reply, the room-secret route's, and then in one file the spec's layout names; it is in no other
answer hostd gives, no log line, no audit row, no file at rest, no variable the engine is asked for. A room whose spec does not name it
is handed nothing; a replaced value is what the next start gets; a forgotten one is refused at the next start.
"""

from __future__ import annotations

import http.client
import io
import json
import urllib.error
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from core.rooms.adapters.vault import HostdVault
from core.workload import layout
from core.security import vault as vault_mod
from hostd.server import create_app
from tests.hostd.test_room_secret_kinds import ask
from tests.plugins.store_room import world  # noqa: F401 - fixture
from tests.rooms.test_room_secrets_route import FULL, ROOM, body, client, gateway, mint, post, rows  # noqa: F401 - harness
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

NAME = "widgets-token"
VALUE = "typed-VALUE-THAT-MUST-REACH-ONE-FILE-AND-NOTHING-ELSE-0123456789"
NEXT = "retyped-VALUE-THAT-MUST-REACH-ONE-FILE-AND-NOTHING-ELSE-9876543210"
ROW = {"name": NAME, "kind": "token", "var": "WIDGETS_TOKEN"}
TEMPLATED = {"name": NAME, "kind": "token", "path": "/tmp/widgets/credentials.json", "template": '{"token": "{{token}}"}'}
OWNER = {"Authorization": f"Bearer {FULL}"}
#: `widgets` as it launches with no account to fill in: the render of its secrets is the subject, not an OAuth grant's.
LAUNCH = {"mcpServers": {"widgets": {"type": "stdio", "command": "widgets-mcp", "args": ["--stdio"], "env": {"WIDGETS_REGION": "eu"}}}}


def owner() -> TestClient:
    """The console's hop: the owner's full bearer, from a caller that is not the rooms broker."""
    return TestClient(create_app(token=FULL), client=("console", 50000))


def type_in(value: str = VALUE, name: str = NAME):
    return owner().put(f"/v1/vault/secret/{name}", headers=OWNER, json={"value": value})


class Through:
    """The rooms broker's urllib opener, answered by hostd's app in this process instead of a socket."""

    def __init__(self, caller: TestClient) -> None:
        self._caller = caller

    def open(self, request, timeout):
        reply = self._caller.post(urlsplit(request.full_url).path, content=request.data, headers={"Content-Type": "application/json"})
        if reply.status_code >= 400:
            raise urllib.error.HTTPError(request.full_url, reply.status_code, "", http.client.HTTPMessage(), io.BytesIO(reply.content))
        return io.BytesIO(reply.content)


@attack("rt-43")
def test_a_typed_value_reaches_the_room_as_one_file_and_one_exported_name_and_the_engine_is_told_no_value(gateway, world):  # noqa: F811
    room = world.install(secrets=[ROW], launch=LAUNCH)
    assert type_in().status_code == 200
    mint(gateway, room.spec.spec_digest, room.spec.secret_names, "t1", "turn-1")

    got = HostdVault("http://vault", opener=Through(client())).hand_over("0000000000000001", room.spec, "t1", "turn-1")
    delivery = layout.render(got.layout, got.secrets, room.spec.env)

    assert dict(got.secrets) == {NAME: VALUE}, "the value is what the owner typed, once"
    assert [(f.path, f.content) for f in delivery.files] == [(f"/run/secrets/{NAME}", VALUE)]
    assert delivery.exports == (("WIDGETS_TOKEN", f"/run/secrets/{NAME}"),), "a variable is a name and a path, never a value"
    assert delivery.env == (), "no launch variable carries it"
    assert VALUE not in repr(delivery.exports) + repr(delivery.env)


@attack("rt-43")
def test_the_row_decides_the_file_the_value_is_in_and_the_value_is_escaped_as_the_template_says(gateway, world):  # noqa: F811
    room = world.install(secrets=[TEMPLATED], launch=LAUNCH)
    value = 'quote"and\\slash-' + VALUE
    assert type_in(value).status_code == 200
    mint(gateway, room.spec.spec_digest, room.spec.secret_names, "t1", "turn-1")

    got = HostdVault("http://vault", opener=Through(client())).hand_over("0000000000000001", room.spec, "t1", "turn-1")
    delivery = layout.render(got.layout, got.secrets, room.spec.env)

    assert [f.path for f in delivery.files] == ["/tmp/widgets/credentials.json"]
    assert json.loads(delivery.files[0].content) == {"token": value}, "a template never lets a value add a key"


@attack("rt-43")
def test_the_value_is_in_one_reply_and_in_no_other_answer_log_row_or_file_hostd_has(gateway, world, tmp_path, caplog):  # noqa: F811
    caplog.set_level("DEBUG")
    room = world.install(secrets=[ROW], launch=LAUNCH)
    answers = [type_in()]

    reply = ask(gateway, room, 1)
    answers += [owner().get(path, headers=OWNER) for path in ("/v1/vault", "/v1/vault/audit?limit=100", "/v1/vault/trail", "/v1/providers",
                                                               "/v1/connect/status", "/v1/account")]
    answers.append(owner().put(f"/v1/vault/secret/{NAME}", headers=OWNER, json={"value": ""}))

    assert reply.status_code == 200 and reply.json()["secrets"] == {NAME: VALUE}
    assert [a for a in answers if VALUE in a.text] == [], "an answer other than the room-secret route's holds the value"
    assert VALUE not in caplog.text
    assert VALUE not in vault_mod.audit_path().read_text(), "the custody trail names the secret and never what it is"
    assert [r["outcome"].split(" (room")[0] for r in rows() if r["action"] == "room_secret"] == ["handed"]
    assert not any(VALUE.encode() in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()), "the value is at rest in a file, sealed or not"


@attack("rt-43")
def test_a_room_whose_accepted_spec_does_not_name_the_secret_is_handed_nothing_however_it_asks(gateway, world):  # noqa: F811
    named = world.install(secrets=[ROW], launch=LAUNCH)
    other = world.install("gadgets", secret_names=[])
    type_in()
    mint(gateway, other.spec.spec_digest, [NAME], "t1", "turn-1")

    reply = client().post(f"/v1/rooms/{ROOM}/secrets", json={"ticket": "t1", "plugin": "gadgets", "trace": "turn-1",
                                                              "spec_digest": other.spec.spec_digest, "secret_names": [NAME]})

    assert reply.status_code == 403 and VALUE not in reply.text
    assert [r["outcome"] for r in rows() if r["action"] == "room_secret"][-1].startswith("refused: ")
    # Control: the plugin that does name it is handed it.
    assert ask(gateway, named, 2).json()["secrets"] == {NAME: VALUE}


def test_it_is_handed_for_one_room_once_and_a_second_ask_for_the_same_pair_is_refused(gateway, world):  # noqa: F811
    room = world.install(secrets=[ROW], launch=LAUNCH)
    type_in()
    one_hostd = client()      # the once-ledger is the running process's, so every ask below is to the same app

    def start(n: int, room_id: str):
        digest, names = room.spec.spec_digest, room.spec.secret_names
        return post(one_hostd, body(mint(gateway, digest, names, f"t{n}"), digest, names, "widgets"), room=room_id)

    first, again, elsewhere = start(1, ROOM), start(2, ROOM), start(3, "fedcba9876543210")

    assert first.status_code == 200 and again.status_code == 409 and VALUE not in again.text
    assert elsewhere.status_code == 200, "the next room's start is handed it under its own ticket"


@attack("rt-43")
def test_a_replaced_value_is_what_the_next_start_gets_and_a_forgotten_one_is_refused_there(gateway, world):  # noqa: F811
    room = world.install(secrets=[ROW], launch=LAUNCH)
    type_in()
    assert ask(gateway, room, 1).json()["secrets"] == {NAME: VALUE}

    assert type_in(NEXT).status_code == 200
    renewed = ask(gateway, room, 2)
    assert renewed.json()["secrets"] == {NAME: NEXT} and VALUE not in renewed.text

    assert owner().delete(f"/v1/vault/secret/{NAME}", headers=OWNER).json()["forgotten"] is True
    gone = ask(gateway, room, 3)
    assert gone.status_code == 404 and "is not held" in gone.text and NEXT not in gone.text
    assert [r["outcome"] for r in rows() if r["action"] == "room_secret"][-1].startswith("refused: ")
