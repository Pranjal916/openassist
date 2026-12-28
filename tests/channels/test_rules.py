"""The channel's small pure rules: the stream pace, the rate-limit wait, how a card fits, the session key and the commands."""

from __future__ import annotations

import asyncio

from core.channels.adapters.loopback import Loopback
from core.channels.adapters.loopback_platform import LoopbackPlatform
from core.channels.app.host import LocalHost
from core.channels.app.intake import RING, Intake
from core.channels.domain.authority import Binding
from core.channels.domain.card_fit import shown
from core.channels.domain.commands import command_of
from core.channels.domain.inbound import Cursor, Inbound, Sender, Status, StatusKind
from core.channels.domain.ops import EditOp, SendOp
from core.channels.domain.outbound import Body, ErrorKind, Sent
from core.channels.domain.pacing import Pace, due, edited, tail
from core.channels.domain.platform import Limits, Secret
from core.channels.domain.ratelimit import MAX_WAIT_S, wait_for
from core.channels.domain.refs import ChatKind, ChatRef
from core.channels.domain.session_key import session_key
from tests.channels.clock import FakeClock
from tests.channels.contract import card

LIMITS = Limits(max_chars=100, min_edit_s=1.0)
LIMITED = Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=3.0)


def test_an_edit_waits_for_min_edit_s_and_for_a_rate_limits_wait():
    pace = Pace(shown="a", last_s=10.0)
    assert not due(pace, "ab", 10.5, LIMITS) and due(pace, "ab", 11.0, LIMITS)
    assert not due(pace, "a", 20.0, LIMITS), "the same text is no edit"
    assert not due(pace, "x" * 101, 20.0, LIMITS), "a text past one message is left to the end"
    hit = edited(pace, "ab", 11.0, LIMITED, LIMITS)
    assert hit.strikes == 1 and hit.shown == "a" and not due(hit, "ab", 13.5, LIMITS) and due(hit, "ab", 14.0, LIMITS)


def test_three_strikes_stop_the_edits_and_the_tail_is_what_the_message_lacks():
    pace = Pace(shown="Hello", last_s=0.0)
    for t in (1.0, 5.0, 9.0):
        pace = edited(pace, "Hello, w", t, LIMITED, LIMITS)
    assert pace.stopped and not due(pace, "Hello, world", 100.0, LIMITS)
    assert tail(pace, "Hello, world") == ", world" and tail(pace, "Goodbye") is None


def test_a_rate_limit_is_waited_only_while_the_waits_add_up_to_60_s():
    assert wait_for(Sent(True), 0) is None
    assert wait_for(LIMITED, 0) == 3.0 and wait_for(LIMITED, MAX_WAIT_S - 3) == 3.0 and wait_for(LIMITED, MAX_WAIT_S - 2) is None
    assert wait_for(Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=-1), 0) is None


def test_a_card_offers_approve_only_whole_and_no_buttons_without_them():
    small = shown(card("send it"), LIMITS)
    assert small.whole and {c.style.value for c in small.choices} == {"approve", "deny"}
    big = shown(card("x" * 200), LIMITS)
    assert not big.whole and [c.style.value for c in big.choices] == ["deny"] and len(big.text) <= LIMITS.max_chars
    plain = shown(card("send it"), Limits(max_chars=100, min_edit_s=1.0, buttons=False))
    assert plain.choices == () and "https://box.local/approvals/7" in plain.text


def test_the_session_key_is_one_per_dm_and_thread_and_a_channel_message_opens_a_thread():
    dm = ChatRef("x", ChatKind.DM, "d1")
    thread = ChatRef("x", ChatKind.THREAD, "c1", "g1", "t1")
    room = ChatRef("x", ChatKind.CHANNEL, "c1", "g1")
    assert session_key(dm).key == "x:dm:d1" and not session_key(dm).opens_thread
    assert session_key(thread).key == "x:thread:g1:t1" and session_key(room).opens_thread
    assert len({session_key(c).key for c in (dm, thread, room)}) == 3


def test_three_commands_and_nothing_else():
    assert [command_of(t) for t in ("/new", " /STOP ", "/status", "/stop now", "/approve", "new")] == ["new", "stop", "status", None, None, None]


def test_the_ring_keeps_the_last_events_reads_after_a_cursor_and_says_when_it_lost_some():
    intake = Intake([Binding("x", "owner")])
    sink = intake.sink_for("x")
    for _ in range(RING + 5):
        sink(Status("x", StatusKind.CONNECTED))
    everything = intake.events(Cursor())
    assert len(everything.items) == RING and everything.items[0].seq == 6 and everything.gap
    later = intake.events(Cursor(intake.epoch, RING + 3))
    assert [n.seq for n in later.items] == [RING + 4, RING + 5] and not later.gap
    assert intake.events(Cursor(intake.epoch, RING + 5)).items == (), "a read drops what the cursor has passed"
    assert later.cursor(Cursor(intake.epoch, RING + 3)) == Cursor(intake.epoch, RING + 5)


def test_a_second_platform_enrols_beside_the_first_and_an_event_naming_another_platform_is_dropped():
    intake = Intake([Binding("x", "owner-x")])
    intake.bind(Binding("y", "owner-y"))
    x, y = ChatRef("x", ChatKind.DM, "d"), ChatRef("y", ChatKind.DM, "d")
    intake.sink_for("x")(Inbound("1", Sender("owner-x"), x, "on x"))
    intake.sink_for("y")(Inbound("1", Sender("owner-y"), y, "on y"))
    intake.sink_for("x")(Inbound("2", Sender("owner-y"), y, "y's owner, through x's adapter"))
    assert [n.event.text for n in intake.events(Cursor()).items] == ["on x", "on y"]
    assert dict(intake.drops) == {"platform": 1}


def test_the_local_host_runs_an_op_on_the_adapter_its_refs_name():
    async def go() -> None:
        clock = FakeClock()
        world = LoopbackPlatform(clock)
        channel = Loopback(world)
        intake = Intake()
        host = LocalHost({world.name: channel}, intake)
        await host.connect(Binding(world.name, "owner"), Secret("placeholder"))
        to = ChatRef(world.name, ChatKind.DM, "d1")
        sent = await host.do(SendOp(to, Body("hi")))
        assert sent.ok and sent.message is not None
        assert (await host.do(EditOp(sent.message, "hello"))).ok
        assert world.messages[sent.message.message_id].typed == "hello"
        assert (await host.do(SendOp(ChatRef("nowhere", ChatKind.DM, "d"), Body("hi")))).error_kind is ErrorKind.NOT_FOUND
        assert [n.event.kind for n in (await host.events(Cursor())).items] == [StatusKind.CONNECTED]
        (enrolled,) = await host.enrolled()
        assert enrolled.connected and enrolled.binding.owner_id == "owner" and enrolled.limits == channel.limits

    asyncio.run(go())


def test_a_secret_never_prints_its_value():
    secret = Secret("not-a-real-token")
    assert "not-a-real-token" not in repr(secret) + str(secret) + f"{secret}" and secret.reveal() == "not-a-real-token"


def test_a_zero_second_rate_limit_waits_and_the_waiting_ends():
    """A platform answering every send with retry_after 0 must not be retried forever."""
    from core.channels.domain.outbound import ErrorKind, Sent
    from core.channels.domain.ratelimit import MAX_WAIT_S, MIN_WAIT_S, wait_for

    limited = Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=0.0)
    spent, tries = 0.0, 0
    while (wait := wait_for(limited, spent)) is not None:
        assert wait > 0
        spent, tries = spent + wait, tries + 1
        assert tries < 1000, "the wait never ran out"
    assert spent <= MAX_WAIT_S
    assert wait_for(Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=0.001), 0.0) == MIN_WAIT_S, "a tiny wait has a floor"
    assert wait_for(Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=2.0), 0.0) == 2.0
