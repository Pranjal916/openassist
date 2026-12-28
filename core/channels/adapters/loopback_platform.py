"""An in-memory chat platform: the far side of `loopback.Loopback`. It keeps posted messages with their buttons, delivers each new message
and press to every live client, redelivers its recent messages on a resume as a real gateway may, and answers a bot call with a rate
limit when told to. People act on it through `post` and `press`; the bot only through the `bot_*` calls its client makes.
"""

from __future__ import annotations

import itertools
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from core.channels.domain.outbound import Choice, ErrorKind, OutFile, Sent
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from core.channels.ports import Clock

__all__ = ["BOT", "Client", "LoopbackPlatform", "Posted", "Press", "User"]

#: How many recent messages a resume redelivers.
_RESUME = 16


@dataclass(frozen=True)
class User:
    id: str
    name: str
    bot: bool = False
    webhook: bool = False


BOT = User("bot-0", "OpenAssist", bot=True)


@dataclass
class Posted:
    """A message as the platform shows it. `typed` is what its author typed; `quote` and `files` ride with it."""

    id: str
    chat: ChatRef
    author: User
    typed: str
    quote: str = ""
    files: tuple[tuple[str, int, str], ...] = ()
    file: OutFile | None = None
    buttons: tuple[Choice, ...] = ()
    outcome: str = ""
    sent_s: float = 0.0
    edits_s: list[float] = field(default_factory=list)

    @property
    def ref(self) -> MessageRef:
        return MessageRef(self.chat, self.id)


@dataclass(frozen=True)
class Press:
    message: Posted
    choice: Choice
    by: User


@dataclass(frozen=True)
class Closed:
    """The platform ended a client for good (a token reset): it is told why, and nothing more reaches it."""

    reason: str


Client = Callable[[Posted | Press | Closed], None]


class LoopbackPlatform:
    name = "loopback"

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._ids = itertools.count(1)
        self.messages: dict[str, Posted] = {}
        self._threads: dict[MessageRef, ChatRef] = {}
        #: user id -> that user's DM chat id, for a platform that names it at connect; empty, no DM is pinned.
        self.dms: dict[str, str] = {}
        self.clients: list[Client] = []
        self._recent: deque[Posted] = deque(maxlen=_RESUME)
        self._throttle: deque[float] = deque()

    # ------------------------------------------------------------------ people --
    def post(self, author: User, chat: ChatRef, typed: str, *, quote: str = "",
             files: tuple[tuple[str, int, str], ...] = (), message_id: str = "") -> Posted:
        """`message_id` pins the id, as a platform whose ids are per chat may reuse one in another chat."""
        msg = Posted(message_id or self._next(), chat, author, typed, quote=quote, files=files, sent_s=self._clock.now())
        self.messages[f"{_where(chat)}/{msg.id}" if message_id else msg.id] = msg
        self._recent.append(msg)
        self._deliver(msg)
        return msg

    def redeliver(self, message_id: str) -> None:
        self._deliver(self.messages[message_id])

    def press(self, message_id: str, style: str, by: User) -> bool:
        """A press of the message's live button of `style`; False when there is none (a retired card has none)."""
        msg = self.messages[message_id]
        choice = next((c for c in msg.buttons if c.style == style), None)
        if choice is None:
            return False
        self._deliver(Press(msg, choice, by))
        return True

    def throttle(self, retry_after_s: float) -> None:
        """The next bot call is answered with a rate limit of `retry_after_s`."""
        self._throttle.append(retry_after_s)

    # ----------------------------------------------------------------- clients --
    def attach(self, client: Client, *, resume: bool) -> None:
        self.clients.append(client)
        for msg in list(self._recent) if resume else ():
            client(msg)

    def close_for_good(self, reason: str) -> None:
        """End every client, as a platform does when it resets the bot's token."""
        clients, self.clients = self.clients, []
        for client in clients:
            client(Closed(reason))

    def detach(self, client: Client) -> None:
        self.clients = [c for c in self.clients if c != client]  # a bound method is a new object at each access, equal to its twin

    # --------------------------------------------------------------------- bot --
    def bot_send(self, chat: ChatRef, text: str, file: OutFile | None, buttons: tuple[Choice, ...] = ()) -> Sent:
        if (limited := self._limited()) is not None:
            return limited
        msg = Posted(self._next(), chat, BOT, text, file=file, buttons=buttons, sent_s=self._clock.now())
        self.messages[msg.id] = msg
        return Sent(True, message=msg.ref)

    def bot_edit(self, ref: MessageRef, text: str) -> Sent:
        msg = self.messages.get(ref.message_id)
        if msg is None or msg.author != BOT:
            return Sent(False, error_kind=ErrorKind.NOT_FOUND)
        if (limited := self._limited()) is not None:
            return limited
        msg.typed = text
        msg.edits_s.append(self._clock.now())
        return Sent(True, message=ref)

    def bot_thread(self, at: MessageRef) -> Sent:
        if (limited := self._limited()) is not None:
            return limited
        parent = at.chat
        if at not in self._threads:                                  # a message has one thread: opening it again answers that one
            self._threads[at] = ChatRef(parent.platform, ChatKind.THREAD, parent.chat_id, parent.scope_id, thread_id=f"t{self._next()}")
        return Sent(True, chat=self._threads[at])

    def bot_retire(self, ref: MessageRef, outcome: str) -> Sent:
        msg = self.messages.get(ref.message_id)
        if msg is None or msg.author != BOT:
            return Sent(False, error_kind=ErrorKind.NOT_FOUND)
        if (limited := self._limited()) is not None:
            return limited
        msg.buttons, msg.outcome = (), outcome
        return Sent(True, message=ref)

    def in_chat(self, chat: ChatRef) -> list[Posted]:
        return [m for m in self.messages.values() if m.chat == chat]

    def _limited(self) -> Sent | None:
        if not self._throttle:
            return None
        return Sent(False, error_kind=ErrorKind.RATE_LIMITED, retry_after_s=self._throttle.popleft())

    def _deliver(self, item: Posted | Press) -> None:
        for client in list(self.clients):
            client(item)

    def _next(self) -> str:
        return str(next(self._ids))


def _where(chat: ChatRef) -> str:
    return f"{chat.scope_id}:{chat.chat_id}:{chat.thread_id}"
