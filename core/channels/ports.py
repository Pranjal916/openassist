"""The channel contract: one small adapter per platform (`Channel`), the sink it hands events to (`Sink`), the way the console reaches
whichever process runs the adapters (`ChannelHost`), the clock the app paces by (`Clock`), and the console's two seams the pump drives:
the chat door (`Door`) and the chat-to-session table (`Threads`).

An adapter maps and sends; it decides nothing about whose words an event is (`domain/authority.py`, applied by `app/intake.py` in the
host and again by `app/pump.py` in the console), nor what a card may offer (`domain/card_fit.py`, applied by `app/host.py`).
`tests/channels/contract.py` is the suite every adapter passes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from core.channels.domain.card_fit import Shown
from core.channels.domain.enrolled import Enrolled
from core.channels.domain.inbound import Cursor, Event, Events
from core.channels.domain.ops import Op
from core.channels.domain.outbound import Body, Sent
from core.channels.domain.platform import Identity, Limits, Secret
from core.channels.domain.refs import ChatRef, MessageRef

__all__ = ["Channel", "ChannelHost", "Clock", "Door", "Filed", "Said", "Sink", "Threads"]


class Sink(Protocol):
    """Where an adapter puts what the platform delivered: every message and press, the owner's or not, and its connection changes."""

    def __call__(self, event: Event) -> None: ...


class Channel(Protocol):
    """One platform. `send`, `connect`, `disconnect` are required; `edit`, `open_thread` and `prompt`'s buttons raise `NotSupported`
    where `limits` says the platform has no such thing. Every call that reaches the platform answers `Sent`: a rate limit or a missing
    permission is a result, never an exception."""

    @property
    def platform(self) -> str: ...

    @property
    def limits(self) -> Limits: ...

    async def connect(self, secret: Secret, sink: Sink, *, is_reconnect: bool = False, owner_id: str = "") -> Identity:
        """Connect, or with `is_reconnect` tear the old connection down first: one live client per adapter, ever. With `owner_id`, a
        platform that names a user's DM with the bot answers it as `Identity.owner_dm`, and fails the connect when it cannot."""
        ...

    async def disconnect(self) -> None: ...

    async def send(self, to: ChatRef, body: Body) -> Sent: ...

    async def edit(self, msg: MessageRef, text: str, *, final: bool) -> Sent:
        """An edit to the text the message already shows answers `ok` (a platform that refuses it is the adapter's to absorb)."""
        ...

    async def typing(self, to: ChatRef) -> Sent: ...

    async def open_thread(self, at: MessageRef, title: str) -> Sent:
        """`Sent.chat` is the thread opened on `at`; when `at` already has one (a replay of the event that opened it), that thread."""
        ...

    async def prompt(self, to: ChatRef, view: Shown) -> Sent:
        """Post `view` exactly: its text and its choices, nothing cut and nothing added. `Sent.message` is the card's message."""
        ...

    async def retire(self, msg: MessageRef, outcome: str) -> Sent:
        """Take every button off `msg` and show `outcome`."""
        ...


class ChannelHost(Protocol):
    """How the console reaches the adapters' process: what is enrolled (never a token), the events after a cursor (waiting up to `wait_s`
    for one), and one operation at a time. `drained` says the replies that were streaming to a channel the owner removed are finished, so its
    client, kept for them, may close."""

    async def enrolled(self) -> tuple[Enrolled, ...]: ...

    async def events(self, after: Cursor, *, wait_s: float = 0.0) -> Events: ...

    async def do(self, op: Op) -> Sent: ...

    async def drained(self, platform: str) -> bool: ...


class Clock(Protocol):
    def now(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


@dataclass(frozen=True)
class Said:
    """What the chat door did with the owner's words: a new run (`steered` False) or a message into the run that is going."""

    trace_id: str
    steered: bool = False
    trusted: bool = True
    duplicate: bool = False


class Door(Protocol):
    """The console's chat door, as a channel uses it: the same turns, steering and Stop the browser has."""

    async def open_session(self, platform: str, title: str) -> str:
        """A new conversation marked as come by `platform`; its id."""
        ...

    async def exists(self, session_id: str) -> bool: ...

    async def say(self, session_id: str, text: str, *, client_msg_id: str, via: str, space: str | None) -> Said | None:
        """The owner's typed words into the conversation: a steer into a run that is going, else a new turn, which holds `space` (the one the
        console filed the chat under, None for none) for its whole life. None when a run is going and nothing is reading its inbox (nothing
        was written)."""
        ...

    async def stop(self, session_id: str) -> bool:
        """The browser's Stop on the conversation's going run; False when none is going."""
        ...

    def frames(self, trace_id: str) -> AsyncIterator[tuple[str, Any]]:
        """The run's turn frames (`TURN_FRAMES`) from its start until it ends."""
        ...

    def follow_ups(self, serve: Callable[[str], tuple[str | None, Callable[[str], None]] | None]) -> None:
        """Ask `serve` of each follow-up turn the console starts by itself once a turn's background tasks have reported: the space the
        conversation's chat is filed in and the relay for its frames, or None for a conversation this channel does not serve."""
        ...


@dataclass(frozen=True)
class Filed:
    """The conversation a chat is filed under and the space the console filed it in (None for none)."""

    session_id: str
    space: str | None = None


class Threads(Protocol):
    """Which conversation a chat's session key is filed under (`domain/session_key.py`): the `channel_threads` table."""

    async def session_of(self, key: str) -> Filed | None:
        """The conversation the console filed `key` under, with the conversation's space put back to the one it filed (an agent's change is
        ignored); None for a row the console did not write, or an earlier one it replaced."""
        ...

    async def file(self, key: str, platform: str, session_id: str, space: str | None = None) -> Filed:
        """Point `key` at `session_id` in `space`, replacing what it pointed at (`/new`)."""
        ...

    async def still_filed(self, filed: Filed, trace_id: str) -> bool:
        """Whether the run `trace_id` still answers in the filed conversation and that conversation is still in the filed space: False stops
        an answer from going out (and when the database cannot say)."""
        ...
