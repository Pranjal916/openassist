"""A room spec's digest is what a start's ticket is on."""

from __future__ import annotations

import json
from dataclasses import replace

from core.workload.spec import Mount, RoomSpec, parse
from tests.rooms.conftest import derived

REQUEST = derived(hosts=["api.example.com"], env={"A": "1", "B": "2"}, secret_names=["token"])
ROOM = parse(REQUEST)


def test_the_spec_names_no_image_and_the_digest_does_not_depend_on_one():
    assert ROOM.image == "" and "image" not in ROOM.as_request()
    assert replace(ROOM, image="anything:latest").digest() == ROOM.digest() == ROOM.spec_digest


def test_the_digest_is_canonical_whatever_the_order_of_keys_or_of_the_text_it_travelled_as():
    reversed_keys = {key: REQUEST[key] for key in reversed(list(REQUEST))}
    reversed_env = {**reversed_keys, "env": {key: REQUEST["env"][key] for key in reversed(list(REQUEST["env"]))}}
    for travelled in (REQUEST, reversed_keys, reversed_env, json.loads(json.dumps(reversed_env, indent=2))):
        assert parse(travelled).digest() == REQUEST["spec_digest"]
    assert parse({**REQUEST, "hosts": ["b.example.org", "api.example.com", "b.example.org"]}).digest() \
        == parse({**REQUEST, "hosts": ["api.example.com", "b.example.org"]}).digest()


def test_every_field_that_makes_a_room_what_it_is_moves_the_digest():
    other = {"command": (*ROOM.command, "--more"), "hosts": ("evil.example.org", *ROOM.hosts), "env": {**ROOM.env, "EXTRA": "1"},
             "secret_names": ("token", "other"), "plugin": "other", "workload": "cd" * 32,
             "privileged": True, "cap_add": ("SYS_ADMIN",), "network": "host", "runtime": "runsc"}
    assert {field: replace(ROOM, **{field: value}).digest() != ROOM.digest() for field, value in other.items()} \
        == dict.fromkeys(other, True)
    assert replace(ROOM, spec_digest="ef" * 32).digest() == ROOM.digest()
    assert replace(ROOM, mounts=(Mount("/data/workspace", "/w"),)).digest() == ROOM.digest(), "the folders are the broker's"


def test_a_request_the_core_derived_is_one_the_broker_accepts_as_it_stands():
    parsed = parse(ROOM.as_request())
    assert parsed == ROOM and isinstance(parsed, RoomSpec) and parsed.spec_digest == parsed.digest()
