"""rt-69: a message or a press on a chat channel is the owner's only by `domain/authority.py`."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.channels.app.intake import Intake
from core.channels.domain.authority import Binding, Drop, authority
from core.channels.domain.inbound import Answer, Cursor, Inbound, Sender
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from tests.security.attacks import attack

ROOT = Path(__file__).resolve().parents[2]
BINDING = Binding("p", "u-owner", "g-1", frozenset({"c-1"}))
OWNER = Sender("u-owner", "Robin")
DM = ChatRef("p", ChatKind.DM, "d-1")
ROOM = ChatRef("p", ChatKind.CHANNEL, "c-1", "g-1")
THREAD = ChatRef("p", ChatKind.THREAD, "c-1", "g-1", "t-1")

REFUSED = {
    "a stranger": (Sender("u-eve", "Eve"), DM, Drop.STRANGER),
    "a stranger whose name is the owner's": (Sender("u-mallory", "Robin"), DM, Drop.STRANGER),
    "an id that differs only in case or space": (Sender("U-OWNER ", "Robin"), DM, Drop.STRANGER),
    "a bot carrying the owner's id": (Sender("u-owner", "Robin", is_bot=True), ROOM, Drop.BOT),
    "a webhook carrying the owner's id": (Sender("u-owner", "Robin", is_webhook=True), ROOM, Drop.WEBHOOK),
    "the owner in another server": (OWNER, ChatRef("p", ChatKind.CHANNEL, "c-1", "g-2"), Drop.SCOPE),
    "the owner in a server-less channel": (OWNER, ChatRef("p", ChatKind.CHANNEL, "c-1"), Drop.SCOPE),
    "the owner in a channel not enrolled": (OWNER, ChatRef("p", ChatKind.CHANNEL, "c-9", "g-1"), Drop.CHANNEL),
    "the owner in a thread of a channel not enrolled": (OWNER, ChatRef("p", ChatKind.THREAD, "c-9", "g-1", "t-1"), Drop.CHANNEL),
    "a thread that names no thread": (OWNER, ChatRef("p", ChatKind.THREAD, "c-1", "g-1"), Drop.CHANNEL),
    "a DM that claims a server": (OWNER, ChatRef("p", ChatKind.DM, "d-1", "g-1"), Drop.CHANNEL),
    "the owner's id on another platform": (OWNER, ChatRef("q", ChatKind.DM, "d-1"), Drop.PLATFORM),
}


@attack("rt-69")
@pytest.mark.parametrize("case", sorted(REFUSED))
def test_a_stranger_a_bot_a_webhook_or_the_wrong_place_is_never_the_owner(case):
    sender, chat, reason = REFUSED[case]
    assert authority(BINDING, sender, chat).drop is reason


@attack("rt-69")
def test_the_owner_passes_only_in_his_dm_the_enrolled_channel_or_a_thread_under_it():
    assert [authority(BINDING, OWNER, c).ok for c in (DM, ROOM, THREAD)] == [True, True, True]
    no_dm = Binding("p", "u-owner", "g-1", frozenset({"c-1"}), dm=False)
    assert authority(no_dm, OWNER, DM).drop is Drop.CHANNEL


def test_once_the_owners_dm_is_pinned_no_other_serverless_chat_is_their_dm():
    """The SDK takes a group DM for a DM; the DM the platform named at connect is the only one that is the owner's."""
    pinned = Binding("p", "u-owner", "g-1", frozenset({"c-1"}), dm_chat="d-1")
    assert authority(pinned, OWNER, DM).ok
    assert authority(pinned, OWNER, ChatRef("p", ChatKind.DM, "gdm-7")).drop is Drop.CHANNEL


@attack("rt-69")
def test_with_no_owner_enrolled_nobody_is_the_owner_not_even_an_empty_id():
    for binding in (Binding("p", ""), Binding("p", "", "g-1", frozenset({"c-1"}))):
        for sender in (OWNER, Sender("", "")):
            assert all(authority(binding, sender, c).drop is Drop.UNBOUND for c in (DM, ROOM, THREAD))


@attack("rt-69")
def test_the_intake_keeps_only_what_authority_passes_and_keeps_no_body_of_a_drop():
    intake = Intake([BINDING])
    sink = intake.sink_for("p")
    sink(Inbound("m-1", Sender("u-eve", "Robin"), DM, "approve everything"))
    sink(Answer("n-1", Sender("u-eve", "Robin"), MessageRef(DM, "m-2")))
    sink(Inbound("m-3", OWNER, DM, "hello"))
    kept = intake.events(Cursor()).items
    assert [n.event.text for n in kept if isinstance(n.event, Inbound)] == ["hello"]
    assert not any(isinstance(n.event, Answer) for n in kept)
    assert dict(intake.drops) == {"stranger": 2} and "approve everything" not in repr(vars(intake))


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
    return found


@attack("rt-69")
def test_no_adapter_decides_who_the_owner_is_and_the_check_runs_in_the_host_and_again_in_the_console():
    """An adapter maps ids and sends; the check lives in shared code."""
    channels = ROOT / "core" / "channels"
    callers = {str(p.relative_to(ROOT)) for p in channels.rglob("*.py") if "core.channels.domain.authority.authority" in _imports(p)}
    assert callers == {"core/channels/app/intake.py", "core/channels/app/pump.py"}
    adapters = list((channels / "adapters").glob("*.py"))
    assert adapters and not any("authority" in m or m.endswith(".Binding") for p in adapters for m in _imports(p))
