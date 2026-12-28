"""One container per room, the audit row at start and stop, the sweep, and the digest."""

from __future__ import annotations

import hashlib
import json

import pytest

from core.rooms.adapters.engine import DockerEngine
from core.rooms.app.kept import KEPT_ROOMS
from core.rooms.app.broker import (IDLE_ROOM_S, RETENTION_DAYS, ROOM_MAX_AGE_S, START_GRACE_S, Broker,
                                   NoSuchRoomError)
from core.rooms.domain.crossing import Decision
from core.rooms.domain.mounts import Grant
from core.workload.spec import Refused, parse
from core.rooms.ports import EngineError
from tests.rooms.conftest import DIGEST, IMAGE, OWNER, PLUGIN, TICKET, TOOLS, TRACE, WORKSPACE, derived, start, wiring
from tests.rooms.tickets import NS, claims_for, sign

CHANGE: dict = {}
SPEC = derived(**CHANGE)


@pytest.fixture(autouse=True)
def a_folder(fake_plugins):
    """The plugin declares `/w` and the owner chose `WORKSPACE` for it."""
    fake_plugins.grants[PLUGIN] = (Grant("/w", "rw", WORKSPACE),)


def go(broker, **change):
    return start(broker, **{**CHANGE, **change})


def test_a_start_makes_one_container_and_one_row_and_a_stop_removes_the_one_and_completes_the_other(
        broker, fake_docker, journal, clock):
    room = go(broker)
    looks = [b.name for b in fake_docker.created if b.kwargs["image"] != IMAGE]          # the one-shot that looked at the folder's way
    assert [b.name for b in fake_docker.created if b.kwargs["image"] == IMAGE] == [f"oa-room-{room}"]
    assert len(looks) == 1 and fake_docker.removed == looks
    live = journal.live()
    assert [r.room for r in live] == [room] and live[0].stopped is None
    assert (live[0].image, live[0].mounts, live[0].network) == (IMAGE, (f"{WORKSPACE}:/w:rw",), None)

    clock.now += 30
    stopped = broker.stop(room)

    assert fake_docker.removed == [*looks, f"oa-room-{room}"] and fake_docker.live == {}
    assert (stopped.stopped, stopped.exit_code) == (clock.now, 143)
    row = journal.get(room)
    assert (row.started, row.stopped, row.exit_code) == (1_000_000.0, clock.now, 143)
    assert journal.live() == []


def test_two_rooms_are_two_containers_and_stopping_one_leaves_the_other(broker, fake_docker, journal):
    first, second = go(broker), go(broker)
    broker.stop(first)
    assert sorted(fake_docker.live) == [f"oa-room-{second}"]
    assert [r.room for r in broker.live()] == [second]


def test_the_digest_is_the_sha256_of_the_canonical_spec_whatever_the_key_order(broker, journal):
    shuffled = {key: SPEC[key] for key in reversed(list(SPEC))}
    one, two = go(broker), broker.start(shuffled, TICKET, TRACE)
    canonical = json.dumps(
        {"command": ["true"], "network": None, "hosts": [], "env": {}, "privileged": False, "cap_add": [],
         "plugin": PLUGIN, "workload": DIGEST, "secret_names": [], "runtime": "runc"},
        sort_keys=True, separators=(",", ":"))
    want = hashlib.sha256(canonical.encode()).hexdigest()
    assert journal.get(one).digest == journal.get(two).digest == want == parse(SPEC).digest()
    assert parse({**SPEC, "env": {"A": "1"}}).digest() != want
    assert parse({**SPEC, "hosts": ["example.org"]}).digest() != want
    assert parse({**SPEC, "image": IMAGE + "-2"}).digest() == want, "the image is the broker's, not the ticket's"
    assert parse({**SPEC, "mounts": [{"src": WORKSPACE, "dst": "/w", "mode": "rw"}]}).digest() == want, "and so are the folders"
    assert journal.get(one).image == IMAGE, "the row names the image the broker filled in"


def test_the_audit_row_never_holds_an_environment_value(broker, journal):
    room = go(broker, env={"TOKEN": "s3cr3t-value"})
    assert "s3cr3t-value" not in repr(journal.get(room))


def test_a_stop_of_an_unknown_or_already_stopped_room_is_no_such_room_and_touches_nothing(
        broker, fake_docker):
    with pytest.raises(NoSuchRoomError):
        broker.stop("f" * 16)
    room = go(broker)
    broker.stop(room)
    removed = list(fake_docker.removed)
    with pytest.raises(NoSuchRoomError):
        broker.stop(room)
    assert fake_docker.removed == removed


def test_a_room_reads_as_running_then_stopped_and_an_unknown_one_is_not_found(broker):
    room = go(broker)
    assert broker.get(room)[1] == "running"
    broker.stop(room)
    record, state = broker.get(room)
    assert state == "stopped" and record.exit_code == 143
    with pytest.raises(NoSuchRoomError):
        broker.get("0" * 16)


def test_an_engine_that_refuses_the_start_leaves_no_container_and_a_closed_row(
        broker, fake_docker, journal, fake_plugins):
    fake_plugins.grants[PLUGIN] = ()                                      # a folder would have the engine refuse the look at it first
    fake_docker.refuse_start = True
    with pytest.raises(EngineError):
        go(broker)
    assert fake_docker.live == {} and journal.live() == []
    (row,) = [journal.get(f"{n:016x}") for n in (1,)]
    assert row.stopped is not None and row.exit_code is None


def test_an_unreachable_engine_is_an_engine_error_and_not_a_crash(journal, clock, policy, vault):
    blind = Broker(DockerEngine("/nonexistent/docker.sock", owner=OWNER), journal, policy, vault, clock=clock, **wiring())
    assert blind.engine_reachable() is False
    with pytest.raises(EngineError):
        blind.start(SPEC, TICKET, TRACE)


def test_the_sweep_stops_a_room_past_its_age_and_leaves_a_younger_one(broker, fake_docker, journal, clock):
    old = go(broker)
    clock.now += ROOM_MAX_AGE_S - 1
    young = go(broker)
    clock.now += 2
    assert broker.sweep() == [old]
    assert sorted(fake_docker.live) == [f"oa-room-{young}"]
    assert journal.get(old).stopped == clock.now


def test_the_sweep_closes_the_row_of_a_container_the_engine_lost_once_the_grace_has_passed(
        broker, fake_docker, journal, clock):
    room = go(broker)
    fake_docker.live.clear()
    assert broker.get(room)[1] == "gone"
    broker.sweep()
    assert journal.get(room).stopped is None, "a young row is not judged lost"
    clock.now += START_GRACE_S + 1
    broker.sweep()
    assert journal.get(room).stopped is not None and journal.live() == []


def test_a_sweep_that_runs_while_the_engine_is_still_creating_the_container_leaves_the_row_open(
        broker, fake_docker, journal, clock, fake_plugins):
    """`start` writes the row before the engine has the container."""
    swept = []
    fake_plugins.grants[PLUGIN] = ()                                      # a folder's look is created first, and the hook is for every create
    fake_docker.while_creating = lambda: swept.append(broker.sweep())
    room = go(broker)
    assert swept == [[]] and journal.get(room).stopped is None
    assert broker.get(room)[1] == "running"
    assert broker.stop(room).exit_code == 143 and fake_docker.live == {}


def test_the_grace_before_a_row_is_judged_lost_outlasts_the_engine_clients_own_timeout():
    from core.rooms.adapters.engine import ENGINE_TIMEOUT_S

    assert START_GRACE_S > ENGINE_TIMEOUT_S


def test_the_sweep_leaves_a_room_alone_while_the_engine_cannot_answer(broker, journal, clock, policy, vault):
    room = go(broker)
    clock.now += ROOM_MAX_AGE_S + 1
    blind = Broker(DockerEngine("/nonexistent/docker.sock", owner=OWNER), journal, policy, vault, clock=clock, **wiring())
    assert blind.sweep() == []
    assert [r.room for r in journal.live()] == [room]


def test_a_sweep_that_meets_a_bug_in_the_engine_raises_it_and_does_not_skip_the_room_every_run(broker, fake_docker, journal, clock):
    """Only a stop that met another stop (`NoSuchRoomError`) and an engine that would not (`EngineError`) leave a room for the next sweep."""
    room = go(broker)
    clock.now += ROOM_MAX_AGE_S + 1
    fake_docker.refuse_remove[f"oa-room-{room}"] = KeyError("State")
    with pytest.raises(KeyError):
        broker.sweep()
    assert [r.room for r in journal.live()] == [room]


def test_rows_are_kept_for_ninety_days_after_the_stop_and_then_forgotten(broker, journal, clock):
    room = go(broker)
    broker.stop(room)
    clock.now += (RETENTION_DAYS - 1) * 86400
    broker.sweep()
    assert journal.get(room) is not None
    clock.now += 2 * 86400
    broker.sweep()
    assert journal.get(room) is None
    assert RETENTION_DAYS == 90


# ---- a room kept for its chat (docs/specs/browser.md, section 1) ---------------------------------------------------------------


def rooms_started(fake_docker) -> int:
    return sum(1 for box in fake_docker.created if box.kwargs["image"] == IMAGE)


def kept(broker, trace=TRACE, chat="c-1", expect="", **change):
    return broker.start(derived(keep=True, **change), TICKET, trace, chat=chat, expect=expect)


def test_two_turns_and_a_resumed_step_of_one_chat_start_one_room_and_the_old_turns_ticket_is_refused(broker, fake_docker, journal, vault, clock):
    room = kept(broker)
    assert kept(broker, expect=room) == room, "the tap's leg joins the room its card was approved in"
    assert kept(broker, trace="turn-2") == room and rooms_started(fake_docker) == 1 and len(vault.asked) == 3, "each start spends its ticket"
    assert journal.get(room).trace == "turn-2" and [r.room for r in journal.live()] == [room]
    stale = sign(claims_for(PLUGIN, TOOLS[0], {}, boot=broker.boot_id(room), now=clock.now, trace=TRACE))
    with pytest.raises(Refused) as refused:
        broker.call(room, TOOLS[0], {}, NS, stale)
    assert refused.value.code == "trace_mismatch"
    fresh = sign(claims_for(PLUGIN, TOOLS[0], {}, boot=broker.boot_id(room), now=clock.now, trace="turn-2"))
    assert broker.call(room, TOOLS[0], {}, NS, fresh).result


@pytest.mark.parametrize("change", ["digest", "tools", "secret", "other chat"])
def test_a_join_with_anything_changed_stops_the_kept_room_and_starts_a_fresh_one(broker, fake_docker, vault, change):
    names = {"secret_names": ["a"]}
    room = kept(broker, **names)
    if change == "tools":
        vault.tools = TOOLS[:1]
    elif change == "secret":
        vault.values = {**vault.values, "a": "fixture-value-of-a-rotated"}
    again = kept(broker, chat="c-2" if change == "other chat" else "c-1", **names, **({"env": {"A": "1"}} if change == "digest" else {}))
    assert again != room and rooms_started(fake_docker) == 2
    assert {r.room for r in broker.live()} == ({room, again} if change == "other chat" else {again})


@pytest.mark.parametrize("before, after", [("pw1", "pw2"), ("pw1", ""), ("", "x")])
def test_a_join_whose_short_or_empty_secret_changed_stops_the_kept_room(broker, fake_docker, vault, before, after):
    """An optional site password set, changed or cleared is a different room, though the strike list drops values that short."""
    names = {"secret_names": ["a"]}
    vault.values = {**vault.values, "a": before}
    room = kept(broker, **names)
    vault.values = {**vault.values, "a": after}
    again = kept(broker, **names)
    assert again != room and rooms_started(fake_docker) == 2 and {r.room for r in broker.live()} == {again}
    assert kept(broker, **names) == again, "the same values still join"


def test_a_resumed_step_whose_kept_room_closed_starts_nothing_and_spends_no_ticket(broker, fake_docker, vault, clock):
    room = kept(broker)
    clock.now += IDLE_ROOM_S + 1
    assert broker.sweep() == [room]
    with pytest.raises(Refused) as refused:
        kept(broker, expect=room)
    assert refused.value.code == "session_ended" and rooms_started(fake_docker) == 1 and len(vault.asked) == 1
    fresh = kept(broker, trace="turn-2")
    assert fresh != room and broker.kept_for(fresh) == ("c-1", True), "a later turn gets a fresh room, said to be one"


def test_a_resumed_step_whose_kept_room_changed_stops_it_and_starts_nothing(broker, fake_docker, vault):
    room = kept(broker)
    vault.tools = TOOLS[:1]
    with pytest.raises(Refused) as refused:
        kept(broker, expect=room)
    assert refused.value.code == "session_ended" and rooms_started(fake_docker) == 1 and broker.live() == []


def test_a_third_kept_room_stops_the_idlest_and_a_room_of_one_turn_is_never_counted(broker, fake_docker, clock):
    turn = go(broker)
    first = kept(broker, chat="c-1")
    clock.now += 5
    second = kept(broker, chat="c-2")
    clock.now += 5
    kept(broker, chat="c-1")                                  # joined: the first is now the less idle
    third = kept(broker, chat="c-3")
    assert KEPT_ROOMS == 2 and {r.room for r in broker.live()} == {turn, first, third} and second not in {r.room for r in broker.live()}


def test_keep_is_in_the_digest_only_when_set_so_every_other_room_keeps_its_own():
    assert parse(SPEC).digest() == parse({**SPEC, "keep": False}).digest() and "keep" not in parse(SPEC).as_request()
    assert parse({**SPEC, "keep": True}).digest() != parse(SPEC).digest() and parse({**SPEC, "keep": True}).as_request()["keep"] is True


def test_a_chat_on_a_room_whose_spec_does_not_keep_it_is_ignored(broker, fake_docker):
    one, two = broker.start(SPEC, TICKET, TRACE, chat="c-1"), broker.start(SPEC, TICKET, "turn-2", chat="c-1")
    assert one != two and rooms_started(fake_docker) == 2


def test_what_crossed_in_a_kept_room_stays_on_the_turn_whose_call_it_was_after_the_room_moves_on(broker, journal):
    room = kept(broker)
    log = journal.egress
    for trace, conn, at in ((TRACE, "c-1", 1_000), ("turn-2", "c-2", 5_000)):
        kept(broker, trace=trace)
        window = log.called(room, trace, f"s-{conn}", TOOLS[0], at)
        log.crossed(room, Decision(conn, "example.org:443", True, "", "", at + 1, at + 2, 1, 1))
        log.returned(window, at + 10)
    for trace, conn in ((TRACE, "c-1"), ("turn-2", "c-2")):
        seen = log.crossings(trace, 50)
        assert [row.conn for row in seen.rows] == [conn] and [r.room for r in seen.rooms] == [room], trace
