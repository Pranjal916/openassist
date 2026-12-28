"""Where a message lives on a platform: a chat (a DM, a channel, or a thread under one) and one message in it. Ids only, as the platform spells them."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = ["ChatKind", "ChatRef", "MessageRef"]


class ChatKind(StrEnum):
    DM = "dm"
    CHANNEL = "channel"
    THREAD = "thread"


@dataclass(frozen=True)
class ChatRef:
    """`scope_id` is the server or workspace ("" for a DM); `chat_id` the DM or the channel (a thread's parent); `thread_id` the thread, "" outside one."""

    platform: str
    kind: ChatKind
    chat_id: str
    scope_id: str = ""
    thread_id: str = ""


@dataclass(frozen=True)
class MessageRef:
    chat: ChatRef
    message_id: str
