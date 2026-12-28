"""Whose words a message or a press is: the ONE owner check every platform passes through, outside every adapter.

An adapter only supplies ids; it never imports this module (an import-linter contract in `pyproject.toml`), because an allowlist checked
inside a platform adapter is where gateways have been bypassed. Ids only, never names; no owner enrolled means nobody is the owner.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.channels.domain.binding import Binding
from core.channels.domain.inbound import Sender
from core.channels.domain.refs import ChatKind, ChatRef

__all__ = ["Binding", "Drop", "Verdict", "authority", "enrolled_place"]


class Drop(StrEnum):
    """Why an event is not the owner's. Counted by reason; the body is never kept."""

    UNBOUND = "unbound"
    PLATFORM = "platform"
    WEBHOOK = "webhook"
    BOT = "bot"
    STRANGER = "stranger"
    SCOPE = "scope"
    CHANNEL = "channel"
    DUPLICATE = "duplicate"


@dataclass(frozen=True)
class Verdict:
    drop: Drop | None = None

    @property
    def ok(self) -> bool:
        return self.drop is None


def authority(binding: Binding, sender: Sender, chat: ChatRef) -> Verdict:
    """The owner's, or the first reason it is not. `sender.name` is never read."""
    who = _who(binding, sender, chat)
    if who is not None:
        return Verdict(who)
    return Verdict(_where(binding, chat))


def enrolled_place(binding: Binding, chat: ChatRef) -> Verdict:
    """Is `chat` a place the owner enrolled, for what goes OUT: their DM while `dm` is on, an enrolled channel of the enrolled server, or a
    thread under one. The host refuses an operation anywhere else (`app/host.py`), so a console bug never posts into a place they did not enrol."""
    if not binding.owner_id:
        return Verdict(Drop.UNBOUND)
    if chat.platform != binding.platform:
        return Verdict(Drop.PLATFORM)
    return Verdict(_where(binding, chat))


def _who(binding: Binding, sender: Sender, chat: ChatRef) -> Drop | None:
    if not binding.owner_id:
        return Drop.UNBOUND
    if chat.platform != binding.platform:
        return Drop.PLATFORM
    if sender.is_webhook:
        return Drop.WEBHOOK
    if sender.is_bot:
        return Drop.BOT
    if sender.user_id != binding.owner_id:
        return Drop.STRANGER
    return None


def _where(binding: Binding, chat: ChatRef) -> Drop | None:
    """A DM reaches the bot from its sender alone, so the owner's id above makes it their DM, and where the platform named their DM at connect
    (`dm_chat`) only that one: a group DM has no server either. Elsewhere: the enrolled server, an enrolled channel, or a thread whose
    parent is one."""
    if chat.kind is ChatKind.DM:
        pinned = not binding.dm_chat or chat.chat_id == binding.dm_chat
        return None if binding.dm and not chat.scope_id and pinned else Drop.CHANNEL
    if not binding.scope_id or chat.scope_id != binding.scope_id:
        return Drop.SCOPE
    if chat.chat_id not in binding.channel_ids or (chat.kind is ChatKind.THREAD) != bool(chat.thread_id):
        return Drop.CHANNEL
    return None
