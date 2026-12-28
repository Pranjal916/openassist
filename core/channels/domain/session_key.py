"""The one function from a chat to the key its session is filed under (`channel_threads`, the console table the channels design adds next).

A DM is one key; `/new` points it at a fresh session. A thread is one session for its life. A top-level message in an enrolled channel
opens a thread first, so its key says so and is never filed itself.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.channels.domain.refs import ChatKind, ChatRef

__all__ = ["SessionKey", "session_key"]


@dataclass(frozen=True)
class SessionKey:
    key: str
    opens_thread: bool = False


def session_key(chat: ChatRef) -> SessionKey:
    if chat.kind is ChatKind.DM:
        return SessionKey(f"{chat.platform}:dm:{chat.chat_id}")
    if chat.kind is ChatKind.THREAD:
        return SessionKey(f"{chat.platform}:thread:{chat.scope_id}:{chat.thread_id}")
    return SessionKey(f"{chat.platform}:channel:{chat.scope_id}:{chat.chat_id}", opens_thread=True)
