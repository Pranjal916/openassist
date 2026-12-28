"""The channel shapes on the hop (`core/channels/domain/wire.py`): every shape comes back as it went."""

from __future__ import annotations

import json

import pytest

from core.channels.domain import wire
from core.channels.domain.authority import Binding
from core.channels.domain.enrolled import Enrolled
from core.channels.domain.inbound import Answer, AttachmentMeta, Cursor, Events, Inbound, Numbered, Outside, Sender, Status, StatusKind
from core.channels.domain.ops import EditOp, PromptOp, RetireOp, SendOp, ThreadOp, TypingOp
from core.channels.domain.outbound import Body, Choice, ChoiceStyle, ErrorKind, OutFile, Prompt, Sent
from core.channels.domain.platform import Identity, Limits
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef

CHAT = ChatRef("discord", ChatKind.THREAD, "c-1", "g-1", "t-1")
MSG = MessageRef(CHAT, "m-1")


def _hop(value):
    """Through JSON text, as the hop carries it."""
    return json.loads(json.dumps(value))


def test_events_come_back_as_they_went():
    events = Events("epoch-1", (
        Numbered(1, Inbound("m-1", Sender("u", "Robin"), CHAT, "hello /stop", 1700, Outside(1, ("quote",)),
                            (AttachmentMeta("a.pdf", 12, "application/pdf"),), "stop")),
        Numbered(2, Answer("nonce-1", Sender("u", "", is_bot=True), MSG)),
        Numbered(3, Status("discord", StatusKind.RESUMED, "after a drop")),
    ), gap=True)
    assert wire.events_in(_hop(wire.events_out(events))) == events


@pytest.mark.parametrize("op", [
    SendOp(CHAT, Body("hi", OutFile("answer.md", b"\x00\xffbytes"), MSG)), SendOp(CHAT, Body("plain")), EditOp(MSG, "edited", True),
    TypingOp(CHAT), ThreadOp(MSG, "a title"), RetireOp(MSG, "Denied"),
    PromptOp(CHAT, Prompt("Send?", "send_mail to=a", (Choice("n1", "Approve once", ChoiceStyle.APPROVE),), "https://x/7")),
])
def test_every_operation_comes_back_as_it_went(op):
    assert wire.op_in(_hop(wire.op_out(op))) == op


def test_the_events_answer_reads_as_the_dict_hostd_wrote():
    """The answer model's `Mapping` face keeps `items()`: the wire key for the events is `events`."""
    from core.clients import hostd_api as api
    dumped = wire.events_out(Events("e", (Numbered(1, Status("discord", StatusKind.CONNECTED)),)))
    answer = api.ChannelEvents(**dumped)
    assert answer == dumped and dict(answer.items()) == dumped and wire.events_in(answer.model_dump()) == wire.events_in(dumped)


def test_results_and_enrolment_come_back_as_they_went():
    for sent in (Sent(True, MSG), Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=2.5), Sent(True, chat=CHAT)):
        assert wire.sent_in(_hop(wire.sent_out(sent))) == sent
    assert wire.sent_in({**wire.sent_out(Sent(False)), "retry_after_s": 3}).retry_after_s == 3.0
    identity = Identity("bot", "app", "OpenAssist", ("g-1",), ("message_content",))
    enrolled = Enrolled(Binding("discord", "u", "g-1", frozenset({"c-2", "c-1"}), False), Limits(2000, 1.0, threads=False), True, identity)
    assert wire.enrolled_in(_hop(wire.enrolled_out(enrolled))) == enrolled
    assert wire.enrolled_in(_hop(wire.enrolled_out(Enrolled(Binding("discord", "u"), Limits(2000, 1.0))))).identity is None


V = {"v": wire.VERSION}


@pytest.mark.parametrize("bad", [
    {**V, "op": "send"},                                                       # no target
    {**V, "op": "launch", "to": {}},                                           # not an operation
    {**V, "op": "typing", "to": {**wire.op_out(TypingOp(CHAT))["to"], "kind": "group"}},
    {**V, "op": "edit", "msg": wire.op_out(EditOp(MSG, "x"))["msg"], "text": "x", "final": "yes"},
    {**V, "op": "send", "to": wire.op_out(TypingOp(CHAT))["to"], "body": {"text": "x", "file": {"name": "f", "data": "not base64!"}, "reply_to": None}},
    {k: v for k, v in wire.op_out(TypingOp(CHAT)).items() if k != "v"},       # no version
    {**wire.op_out(TypingOp(CHAT)), "v": wire.VERSION + 1},                   # another build's
    "send",
])
def test_an_operation_the_console_does_not_send_is_refused(bad):
    with pytest.raises(wire.WireError):
        wire.op_in(bad)


def test_an_event_that_does_not_decode_is_a_dead_letter_read_past_and_the_rest_arrive():
    good = wire.events_out(Events("e", (Numbered(1, Status("discord", StatusKind.CONNECTED)), Numbered(3, Status("discord", StatusKind.RESUMED)))))
    good["events"].insert(1, {"seq": 2, "event": {"type": "press"}})
    good["events"].append({"seq": 4, "event": {**good["events"][0]["event"], "kind": "exploded"}})
    got = wire.events_in(_hop(good))
    assert [n.seq for n in got.items] == [1, 3] and got.dead == (2, 4)
    assert got.cursor(Cursor("e", 0)) == Cursor("e", 4), "the cursor moves past a dead letter, so it is never read again"


def test_a_read_or_a_result_of_the_wrong_shape_or_version_is_refused_whole():
    with pytest.raises(wire.WireError):
        wire.events_in({**V, "epoch": "e", "gap": False, "events": [{"seq": True, "event": wire.events_out(Events("e"))}]})
    with pytest.raises(wire.WireError):
        wire.events_in({**wire.events_out(Events("e")), "v": wire.VERSION + 1})
    with pytest.raises(wire.WireError):
        wire.sent_in({**wire.sent_out(Sent(False)), "error_kind": "exploded"})
    with pytest.raises(wire.WireError):
        wire.sent_in({k: v for k, v in wire.sent_out(Sent(True)).items() if k != "v"})
