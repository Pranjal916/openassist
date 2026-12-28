"""`PUT /plugins/{name}/switch {on}`, `POST /plugins/{name}/restart` and `POST /plugins/{name}/try-now`: a plugin's page's On/Off switch, the Room card's Restart and Try now."""

from __future__ import annotations

import pytest

from core.plugins.ports import Room, Unavailable
from tests.api.test_plugin_postures import api, postures, put, world  # noqa: F401  (the fixtures)


def switch(api, on, plugin: str = "widgets"):
    return api.put(f"/api/v1/plugins/{plugin}/switch", json={"on": on})


def page(api) -> dict:
    return api.get("/api/v1/plugins/widgets").json()


class FakeRooms:
    """The console's door to the broker (`ConsoleRooms`), with the rooms it lists, the stops and Try nows it was asked for, and whether the stack names a broker."""

    def __init__(self, rooms=(), down: str = "", named: bool = True, lifted: bool = True) -> None:
        self.rooms, self.down, self.named, self.lifted, self.stopped, self.tried = list(rooms), down, named, lifted, [], []

    def configured(self) -> bool:
        return self.named

    def of(self, plugin: str):
        if self.down:
            raise Unavailable(self.down)
        return tuple(self.rooms)

    def stop(self, room: str) -> None:
        if self.down:
            raise Unavailable(self.down)
        self.stopped.append(room)

    def try_now(self, plugin: str) -> bool:
        if self.down:
            raise Unavailable(self.down)
        self.tried.append(plugin)
        return self.lifted


@pytest.fixture(autouse=True)
def none_running(api):
    """By default no room of the plugin runs: the console's door to the broker is `fake`'s, as the door builds it (`app.state.plugin_rooms`)."""
    api.app.state.plugin_rooms = fake = FakeRooms()
    return fake


@pytest.fixture
def rooms(none_running):
    """Two rooms of the plugin: one idle, one with a call running."""
    none_running.rooms = [Room("a" * 16, False), Room("b" * 16, True)]
    return none_running


def test_off_turns_every_tool_off_and_the_page_says_the_plugin_is_off(api):
    assert page(api)["on"] is True

    reply = switch(api, False)

    assert reply.status_code == 200 and reply.json() == {"on": False, "tools": {"get_me": "off", "create_issue": "off"}, "says": ""}
    assert postures() == {"get_me": "off", "create_issue": "off", "search_code": "off"}
    shown = page(api)
    assert shown["on"] is False and {t["posture"] for t in shown["tools"]} == {"off"}
    assert [c["says"] for c in shown["changes"]] == ["You switched it off: 2 tools that were on are Off now."]


def test_on_puts_each_tool_back_and_the_page_says_the_plugin_is_on(api):
    switch(api, False)

    reply = switch(api, True)

    assert reply.status_code == 200 and reply.json() == {"on": True, "tools": {"get_me": "allow", "create_issue": "ask"}, "says": ""}
    assert postures() == {"get_me": "allow", "create_issue": "ask", "search_code": "off"}
    assert page(api)["on"] is True


def test_on_for_a_plugin_that_is_on_and_off_for_one_that_is_off_write_nothing_and_say_so_alike(api):
    assert switch(api, True).json() == {"on": True, "tools": {}, "says": ""}
    switch(api, False)
    assert switch(api, False).json() == {"on": False, "tools": {}, "says": ""}


def test_off_holds_for_a_call_the_page_never_offered_and_a_flip_back_is_the_owners(api):
    """The sentinel reads `settings.json` at every decision; what the switch wrote is what it reads."""
    switch(api, False)
    assert {t["name"]: t["posture"] for t in page(api)["tools"]} == {"get_me": "off", "create_issue": "off", "search_code": "off"}
    assert put(api, "get_me", "ask").status_code == 200, "a tool turned on by hand is the owner's own and is not undone"
    assert page(api)["on"] is True


@pytest.mark.parametrize("body", [{}, {"on": "yes"}, {"on": 1}, {"on": None}, {"switch": True}])
def test_a_body_that_is_not_on_true_or_false_is_refused(api, body):
    reply = api.put("/api/v1/plugins/widgets/switch", json=body)
    assert reply.status_code == 400 and reply.json()["error"] == "bad_switch"
    assert postures() == {"get_me": "allow", "create_issue": "ask", "search_code": "off"}


def test_a_plugin_that_is_not_installed_is_not_found(api):
    for on in (True, False):
        reply = switch(api, on, "ghost")
        assert reply.status_code == 404 and reply.json()["error"] == "no_such_plugin"


def test_off_stops_the_plugins_idle_rooms_and_says_what_it_left(api, rooms):
    reply = switch(api, False)

    assert reply.status_code == 200 and rooms.stopped == ["a" * 16], "the room with a call running was left to finish it"
    assert reply.json()["says"] == "1 running room was left to finish its call; the next call starts a fresh one."
    assert postures()["get_me"] == "off"


def test_off_stands_when_the_broker_cannot_be_asked_and_says_the_rooms_were_not_stopped(api, rooms):
    rooms.down = "the rooms broker could not be reached"

    reply = switch(api, False)

    assert reply.status_code == 200 and postures()["get_me"] == "off"
    assert "rooms could not be reached" in reply.json()["says"]


def test_a_stack_with_no_broker_named_has_no_room_to_stop(api, none_running):
    none_running.named = False
    assert switch(api, False).json()["says"] == ""


def test_restart_stops_the_plugins_idle_rooms_through_the_brokers_stop(api, rooms):
    reply = api.post("/api/v1/plugins/widgets/restart")

    assert reply.status_code == 200
    assert reply.json() == {"stopped": 1, "busy": 1, "says": "1 running room was left to finish its call; the next call starts a fresh one."}
    assert rooms.stopped == ["a" * 16]


def test_restart_with_no_room_running_stops_nothing_and_says_nothing(api, rooms):
    rooms.rooms = []
    assert api.post("/api/v1/plugins/widgets/restart").json() == {"stopped": 0, "busy": 0, "says": ""}


def test_restart_says_when_the_broker_cannot_be_asked_and_for_an_unknown_plugin(api, rooms):
    rooms.down = "the rooms broker could not be reached"
    down = api.post("/api/v1/plugins/widgets/restart")
    assert down.status_code == 503 and down.json()["error"] == "rooms_unreachable"
    assert api.post("/api/v1/plugins/ghost/restart").status_code == 404


def test_restart_on_a_stack_with_no_broker_named_stops_none(api, none_running):
    none_running.named = False
    assert api.post("/api/v1/plugins/widgets/restart").json() == {"stopped": 0, "busy": 0, "says": ""}


def test_try_now_asks_the_broker_to_begin_counting_the_plugins_failed_starts_again(api, none_running):
    reply = api.post("/api/v1/plugins/widgets/try-now")

    assert reply.status_code == 200 and reply.json() == {"lifted": True} and none_running.tried == ["widgets"]


def test_try_now_says_when_the_broker_cannot_be_asked(api, none_running):
    none_running.down = "the rooms broker could not be reached"

    reply = api.post("/api/v1/plugins/widgets/try-now")

    assert reply.status_code == 503 and reply.json()["error"] == "rooms_unreachable"


def test_try_now_for_an_unknown_plugin_is_not_found_and_on_a_stack_with_no_broker_lifts_nothing(api, none_running):
    assert api.post("/api/v1/plugins/ghost/try-now").status_code == 404
    none_running.named = False
    assert api.post("/api/v1/plugins/widgets/try-now").json() == {"lifted": False}
    assert none_running.tried == []
