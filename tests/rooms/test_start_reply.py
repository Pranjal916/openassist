"""A start answers the room, hostd's tools, and from the bridge's session alone the server's list, its pin and the image key."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.plugins.domain import describe
from core.rooms.adapters.http import create_app
from core.rooms.domain.grants import Grants
from core.rooms.ports import Checked
from core.sandbox.rooms import RoomsBroker
from core.workload.spec import parse
from tests.rooms.conftest import DIGEST, PLUGIN, TICKET, TRACE, TOOLS, derived
from tests.rooms.fakes import KEY

HEADERS = {"X-Room-Ticket": TICKET, "X-Room-Trace": TRACE}


@pytest.fixture
def console(broker, images):
    return TestClient(create_app(broker, images, Grants()), client=("console", 50000))


def test_a_start_answers_the_servers_list_as_sent_its_pin_and_the_image_key_beside_the_tools_hostd_named(console, fake_bridge):
    fake_bridge.tools = [{"name": "get_current_time", "description": "Now", "inputSchema": {"type": "object", "properties": {"tz": {}}},
                          "annotations": {"readOnlyHint": True}}, {"name": "convert_time", "inputSchema": {"type": "object"}}]
    reply = console.post("/v1/rooms", json=derived(), headers=HEADERS)
    assert reply.status_code == 201
    body = reply.json()
    assert body["listed"] == fake_bridge.tools and body["pin"] == fake_bridge.pin and body["closure"] == KEY
    assert body["tools"] == list(TOOLS) and body["boot_id"].endswith(":" + body["room"])


@pytest.mark.parametrize(("said", "kept"), [
    ("Tells the time in any zone.", "Tells the time in any zone."),
    ("Tells the time.\n\nSecond paragraph\twith  gaps.", "Tells the time. Second paragraph with gaps."),
    ("Clock\x1b[31m\u202e tools" + "\u034f\ufe0f", "Clock [31m tools"),
    ("word " * 60, None),
    ("", ""),
    ("   \n ", ""),
])
def test_a_start_answers_what_the_server_says_it_is_for_as_one_clean_line_of_at_most_a_hundred_characters(console, fake_bridge, said, kept):
    """The server's own `instructions` is untrusted text: the broker makes it one line, the same cut a registry's description gets (`describe.summary`), before the console sees it."""
    fake_bridge.instructions = said
    body = console.post("/v1/rooms", json=derived(), headers=HEADERS).json()
    if kept is None:
        assert 1 < len(body["summary"]) <= describe.SUMMARY_MAX and body["summary"].endswith("…")
    else:
        assert body["summary"] == kept
    assert all(c.isprintable() for c in body["summary"]) and "\n" not in body["summary"]


def test_an_install_rooms_answer_names_the_image_the_checked_entry_pins(console, fake_plugins, fake_docker, vault):
    """An install room has no accepted pin: its answer is how the console learns the list and the hash it records."""
    vault.tools = ()                          # hostd offers an install room no tool
    fake_plugins.absent.add(PLUGIN)
    fake_plugins.listing[PLUGIN] = Checked(DIGEST, ("true",), {}, key="cd" * 32)
    fake_docker.holding.add("openassist-image:" + "cd" * 32)
    body = console.post("/v1/rooms", json=derived(), headers=HEADERS).json()
    assert body["closure"] == "cd" * 32 and body["listed"] and body["pin"]


def test_the_driver_hands_back_the_whole_answer_and_start_still_answers_the_room(console):
    def transport(method, path, body, headers):
        reply = console.request(method, path, json=body, headers=headers)
        return reply.status_code, reply.json()

    driver = RoomsBroker(transport)
    spec = parse(derived())
    answer = driver.started(spec, TICKET, TRACE)
    assert set(answer) == {"room", "boot_id", "tools", "listed", "pin", "closure", "summary", "renewed"}
    assert driver.start(spec, TICKET, TRACE) != answer["room"] and driver.stop(answer["room"]) == 143


def test_the_driver_asks_for_an_image_on_the_images_route_and_waits_for_a_pull_or_a_build(images, console):
    from tests.rooms.conftest import OCI

    def transport(method, path, body, headers):
        reply = console.request(method, path, json=body, headers=headers)
        return reply.status_code, reply.json()

    assert RoomsBroker(transport).image(OCI)["digest"] == OCI["digest"]
    from core.sandbox import rooms as driver

    assert driver.START_TIMEOUT_S > 150 and driver.IMAGE_TIMEOUT_S > driver.START_TIMEOUT_S
