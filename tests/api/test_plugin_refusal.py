"""`GET /plugins/{name}` carries `last_refusal: {at, code, sentence}` when the rooms broker says its last start
of that plugin was refused, and `until` (epoch seconds) while the plugin rests after failed starts."""

from __future__ import annotations

import importlib

import pytest

from core.plugins.adapters.refusals import BrokerRefusals
from core.plugins.ports import StartRefusal
from core.sandbox.rooms import RoomsBroker
from tests.api.test_plugins_pages import World, api, detail, sentinel, vault, world  # noqa: F401  (the fixtures)
from tests.security.attacks import attack

pages_routes = importlib.import_module("core.api.v1.plugins_pages")
AT_MS = 1_787_000_000_250
SENTENCE = "widgets: '/etc/docs' is at or under /etc, which the kernel or the system keeps and no room is given"
SAID = StartRefusal(AT_MS, "mount_system", SENTENCE)


class Broker:
    """What the rooms broker kept: a refusal by plugin, and the names the console asked for."""

    def __init__(self) -> None:
        self.kept: dict[str, StartRefusal] = {}
        self.asked: list[str] = []

    def last(self, plugin: str) -> StartRefusal | None:
        self.asked.append(plugin)
        return self.kept.get(plugin)


@pytest.fixture
def broker(monkeypatch) -> Broker:
    stand_in = Broker()
    monkeypatch.setattr(pages_routes, "BrokerRefusals", lambda: stand_in)
    return stand_in


def test_a_plugins_page_carries_the_refusal_the_broker_kept_for_it(api, world, broker):  # noqa: F811
    world.install()
    broker.kept["widgets"] = SAID

    page = detail(api)

    assert page["last_refusal"] == {"at": AT_MS, "code": "mount_system", "sentence": SENTENCE}
    assert page["tools"], "the rest of the page is what it was"


def test_a_resting_plugins_page_carries_the_second_its_rest_ends_in_epoch_seconds(api, world, broker):  # noqa: F811
    world.install()
    broker.kept["widgets"] = StartRefusal(1_787_000_000_000, "resting", "Widgets keeps failing to start; it rests until 14:05. Try now on its page.", 1_787_000_300)

    page = detail(api)

    assert page["last_refusal"] == {"at": 1_787_000_000_000, "code": "resting", "until": 1_787_000_300,
                                    "sentence": "Widgets keeps failing to start; it rests until 14:05. Try now on its page."}


def test_a_plugin_the_broker_kept_nothing_for_has_no_field_at_all(api, world, broker):  # noqa: F811
    world.install()
    assert "last_refusal" not in detail(api)


def test_a_page_shows_its_own_plugins_refusal_and_asks_for_that_plugin_only(api, world, broker):  # noqa: F811
    world.install()
    world.install("gadgets")
    broker.kept["gadgets"] = SAID

    assert "last_refusal" not in detail(api, "widgets")
    assert broker.asked == ["widgets"]
    assert detail(api, "gadgets")["last_refusal"]["code"] == "mount_system"
    assert broker.asked == ["widgets", "gadgets"]


def test_the_list_never_asks_the_broker(api, world, broker):  # noqa: F811
    world.install()
    broker.kept["widgets"] = SAID

    assert api.get("/api/v1/plugins").status_code == 200

    assert broker.asked == [] and "last_refusal" not in api.get("/api/v1/plugins").json()[0]


@pytest.mark.parametrize("down", [OSError("connection refused"), None], ids=["unreachable", "refuses the console"])
def test_a_broker_that_cannot_answer_leaves_the_page_as_it_was(api, world, monkeypatch, down):  # noqa: F811
    world.install()
    before = detail(api)

    def transport(method, path, body, headers):
        if down is not None:
            raise down
        return 403, {"error": {"code": "caller_not_granted", "msg": "no"}}

    monkeypatch.setattr(pages_routes, "BrokerRefusals", lambda: BrokerRefusals(RoomsBroker(transport)))

    after = api.get("/api/v1/plugins/widgets")
    assert after.status_code == 200 and after.json() == before and "last_refusal" not in after.json()


@attack("rt-55")
def test_the_agents_credentials_cannot_read_the_page_that_carries_it(api, world, broker, monkeypatch):  # noqa: F811
    """The sentence names the folder the owner chose. The agent holds nothing, the shared cell token or a live turn capability."""
    cell, turn = "the-shared-cell-bearer-not-a-real-secret", "a-live-turn-capability-not-a-real-secret"
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", cell)
    monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == turn, "t-1"))
    world.install()
    broker.kept["widgets"] = SAID

    for held in ({}, {"Authorization": f"Bearer {cell}"}, {"Authorization": f"Bearer {turn}"}):
        reply = api.get("/api/v1/plugins/widgets", headers={"Authorization": "", **held})
        assert reply.status_code == 401 and "/etc/docs" not in reply.text, held
    assert broker.asked == [], "refused before the page was composed"

    assert "/etc/docs" in api.get("/api/v1/plugins/widgets").text, "control: the owner's bearer reads it"
