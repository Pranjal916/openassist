"""The room core derives for a plugin of the store is the room the broker starts, and the sentinel's ticket is on its digest."""

from __future__ import annotations

import pytest

from core.rooms.adapters import engine as engine_mod
from core.rooms.app.broker import Broker
from core.workload.spec import Refused, RoomSpecError, parse
from core.rooms.ports import Handover
from core.security import capability as capability_mod
from core.security import roomticket
from tests.plugins import widgets
from tests.plugins.store_room import world  # noqa: F401  (the fixture)
from tests.plugins.test_room_ticket import ALLOWED, Sentinel
from tests.rooms.conftest import OWNER, TRACE, wiring
from tests.rooms.fakes import FakePlugins

TOKEN = "fixture-access-token-not-real"


class TicketedVault:
    """What hostd's route does with a ticket: it hands over only for the digest the sentinel's ticket is on."""

    def __init__(self, ticketed: str) -> None:
        self.ticketed, self.asked = ticketed, []

    def hand_over(self, room, spec, ticket, trace):
        self.asked.append((room, spec.spec_digest, ticket))
        if spec.spec_digest != self.ticketed:
            raise Refused("secret_refused", "no live decision from the sentinel authorises this start")
        return Handover({name: TOKEN for name in spec.secret_names}, ("list_accounts",))


@pytest.fixture
def sentinel(world, monkeypatch):  # noqa: F811
    """The sentinel, asked for a stored plugin's room as core asks; `sentinel.ticket` is what core got back."""
    asked = Sentinel(monkeypatch, ALLOWED)
    with capability_mod.use("the-turns-capability"):
        asked.ticket, why = roomticket.room_ticket(world.install(launch=widgets.LAUNCH_WITHOUT_ACCOUNT), trace_id="t", span_id="s")
    assert asked.ticket is not None, why
    return asked


@pytest.fixture
def ticket(sentinel):
    return sentinel.ticket


@pytest.fixture
def vault(sentinel):
    """The ticket is on the digest the sentinel was told, which is all a ticket is on."""
    return TicketedVault(sentinel.posts[0][1]["tool_input"]["spec_digest"])


@pytest.fixture
def served(fake_docker, journal, clock, policy, vault, ticket):
    ids = iter(f"{n:016x}" for n in range(1, 100))
    return Broker(engine_mod.DockerEngine(client=fake_docker, owner=OWNER), journal, policy, vault, clock=clock,
                  new_id=lambda: next(ids), **wiring(plugins=FakePlugins(ticket.spec.workload)))


def posted(ticket, **change):
    """What reaches the broker: the derived room, which names no image, and what the agent changed."""
    return {**ticket.spec.as_request(), **change}


def test_the_ticket_names_the_digest_the_broker_recomputes(served, ticket, vault, fake_docker, journal):
    room = served.start(posted(ticket), "tk-1", TRACE)
    box = fake_docker.live[f"oa-room-{room}"]
    assert vault.asked == [(room, ticket.digest, "tk-1")] and journal.get(room).digest == ticket.digest
    assert box.kwargs["command"] == list(ticket.spec.command) and box.kwargs["environment"]["OPENASSIST_SECRETS_DIR"]
    assert set(ticket.spec.env) <= set(box.kwargs["environment"])


FIELDS = [("command", ["/bin/sh", "-c", "cat /run/secrets/gmail"]),
          ("hosts", ["gmail.googleapis.com", "evil.example.org"]), ("env", {"HTTPS_PROXY": "http://evil.example.org"}),
          ("secret_names", ["gmail", "other"])]


@pytest.mark.parametrize(("field", "value"), FIELDS, ids=[field for field, _ in FIELDS])
def test_a_start_that_changes_any_field_the_agent_posts_is_not_the_one_the_ticket_buys(
        served, ticket, vault, fake_docker, field, value):
    kept = posted(ticket)
    with pytest.raises(Refused) as unsigned:                   # the agent leaves the ticketed digest on its changed spec
        served.start({**kept, field: value}, "tk-1", TRACE)
    assert unsigned.value.code == "digest_mismatch" and vault.asked == []
    resigned = {**kept, field: value}
    resigned["spec_digest"] = parse(resigned).digest()         # or signs its own: the broker is satisfied, the ticket is not
    with pytest.raises(Refused) as foreign:
        served.start(resigned, "tk-1", TRACE)
    assert foreign.value.code == "secret_refused" and fake_docker.created == []
    assert served.start(kept, "tk-1", TRACE)                           # control: the derived room starts


def test_a_spec_that_names_no_command_is_refused_and_the_engine_is_never_asked(served, ticket, fake_docker, vault):
    """The image inherits the base's `CMD ["python3"]`, so a room with no command of its own runs something nobody chose."""
    kept = posted(ticket)
    for bare in ({**kept, "command": []}, {key: value for key, value in kept.items() if key != "command"}):
        with pytest.raises(RoomSpecError, match="command"):
            served.start({**bare, "spec_digest": "ab" * 32}, "tk-1", TRACE)
        with pytest.raises(RoomSpecError, match="command"):
            parse({**bare, "secret_names": [], "plugin": "", "workload": "", "spec_digest": ""})
    assert fake_docker.created == [] and vault.asked == []
    assert served.start(kept, "tk-1", TRACE)
