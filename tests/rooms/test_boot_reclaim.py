"""At boot the broker removes the rooms the last run left, and nothing that is not its own."""

from __future__ import annotations

from core.rooms.adapters.engine import LABEL, OWNER_LABEL
from core.rooms.ports import EngineError
from tests.rooms.conftest import IMAGE, OWNER, make_broker, start

HOSTS = {"hosts": ["gmail.googleapis.com"]}
OTHER_OWNER = "broker-b"


def restarted(fake_docker, journal, clock, policy, vault):
    """The broker after a restart: the same engine, the same audit file (so the same owner), no session for anything."""
    return make_broker(fake_docker, journal, clock, policy, vault, first_id=0x100)


def foreign(fake_docker, room: str, **labels: str) -> None:
    """A container and a network named as a room's, made by something else."""
    fake_docker.containers.create(IMAGE, name=f"oa-room-{room}", labels=labels)
    fake_docker.networks.create(f"oa-room-{room}", labels=labels)


def test_a_restart_removes_every_room_the_last_run_left_with_its_proxy_and_network_and_closes_its_row(
        broker, fake_docker, journal, clock, policy, vault):
    plain, with_proxy = start(broker), start(broker, **HOSTS)
    said: list[str] = []

    after = restarted(fake_docker, journal, clock, policy, vault)
    assert sorted(after.reclaim(said.append)) == sorted([plain, with_proxy])

    assert fake_docker.live == {} and list(fake_docker.nets) == ["bridge"]
    assert journal.live() == []
    assert all(journal.get(room).stopped == clock.now for room in (plain, with_proxy))
    assert sorted(line for line in said if plain in line or with_proxy in line) == sorted(said) and len(said) == 2
    assert all("removed" in line for line in said)


def test_a_room_of_another_broker_on_the_same_engine_is_not_touched(fake_docker, journal, clock, policy, vault):
    foreign(fake_docker, "00000000000000b1", **{LABEL: "00000000000000b1", OWNER_LABEL: OTHER_OWNER})
    said: list[str] = []

    assert restarted(fake_docker, journal, clock, policy, vault).reclaim(said.append) == []

    assert "oa-room-00000000000000b1" in fake_docker.live and "oa-room-00000000000000b1" in fake_docker.nets
    assert said == []


def test_a_container_without_the_room_label_is_not_touched_whatever_its_name(fake_docker, journal, clock, policy, vault):
    foreign(fake_docker, "00000000000000c1")                                         # named as a room, no label at all
    foreign(fake_docker, "00000000000000c2", **{OWNER_LABEL: OWNER})                  # this owner's label alone is not a room's
    fake_docker.containers.create(IMAGE, name="unrelated", labels={LABEL: "00000000000000c3", OWNER_LABEL: OWNER})   # labelled, not named as a room
    said: list[str] = []

    restarted(fake_docker, journal, clock, policy, vault).reclaim(said.append)

    assert {"oa-room-00000000000000c1", "oa-room-00000000000000c2", "unrelated"} <= set(fake_docker.live)
    assert {"oa-room-00000000000000c1", "oa-room-00000000000000c2"} <= set(fake_docker.nets)
    assert all("unrelated" not in line for line in said)


def test_a_row_the_engine_has_nothing_for_is_closed_without_a_removal_line(broker, fake_docker, journal, clock, policy, vault):
    room = start(broker)
    fake_docker.live.clear()
    said: list[str] = []

    assert restarted(fake_docker, journal, clock, policy, vault).reclaim(said.append) == []

    assert journal.live() == [] and journal.get(room).stopped == clock.now and said == []


def test_an_engine_that_does_not_answer_leaves_the_rooms_to_the_sweep_and_does_not_crash_the_boot(
        broker, fake_docker, journal, clock, policy, vault, monkeypatch):
    room = start(broker)
    after = restarted(fake_docker, journal, clock, policy, vault)

    def silent():
        raise EngineError("the engine did not answer")

    monkeypatch.setattr(after._engine, "held", silent)
    said: list[str] = []

    assert after.reclaim(said.append) == []

    assert f"oa-room-{room}" in fake_docker.live and [r.room for r in journal.live()] == [room]
    assert len(said) == 1 and "did not answer" in said[0]


def test_a_room_the_engine_will_not_remove_is_said_and_the_others_still_go(broker, fake_docker, journal, clock, policy, vault, monkeypatch):
    stuck, other = start(broker), start(broker)
    after = restarted(fake_docker, journal, clock, policy, vault)
    real = after._engine.remove

    def remove(room: str):
        if room == stuck:
            raise EngineError("the engine did not remove the room")
        return real(room)

    monkeypatch.setattr(after._engine, "remove", remove)
    said: list[str] = []

    assert after.reclaim(said.append) == [other]

    assert [r.room for r in journal.live()] == [stuck] and f"oa-room-{stuck}" in fake_docker.live
    assert any(stuck in line and "not removed" in line for line in said) and any(other in line and "removed" in line for line in said)
