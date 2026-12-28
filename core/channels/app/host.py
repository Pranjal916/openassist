"""The adapters' side of `ChannelHost`, in one process: the channels service runs it (`service.py`) for the console alone; in
tests it is the console's host directly.

It connects each platform's adapter to `intake.sink_for(platform)` under the owner binding it was enrolled with, one connect at a time per
platform (a lock, so two checks or a check racing the reconnect at start never build two clients), answers what is enrolled (ids and limits,
never the token), waits on the intake's ring for a reader, and runs one operation on the adapter its refs name, only into a place the binding
enrolled (`authority.enrolled_place`): anything else is `forbidden` and the adapter is never called.
A card is fitted here (`card_fit.shown`), never in the adapter: an adapter is handed only the text and the choices it may show, so it never
holds an Approve nonce for an action it could not show whole. **Pairing names the owner** (`pair`): a message that is the code is held as
a `Claim` and never reaches the intake; nobody is obeyed until the owner enrols the claim in the browser (the service's PUT with `pair`).
**Remove obeys nobody at once** (`remove`); with a reply streaming the client stays for replies alone, until `drained` or `DRAIN_S`.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import secrets
import threading
import time
from dataclasses import dataclass, replace
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from core.channels.app.intake import Intake
from core.channels.domain.authority import enrolled_place
from core.channels.domain.binding import Binding
from core.channels.domain.card_fit import shown
from core.channels.domain.enrolled import Enrolled
from core.channels.domain.inbound import Cursor, Event, Events, Inbound, Status, StatusKind
from core.channels.domain.ops import EditOp, Op, PromptOp, RetireOp, SendOp, ThreadOp, TypingOp
from core.channels.domain.outbound import ErrorKind, Sent
from core.channels.domain.platform import Identity, NotSupported, Secret
from core.channels.domain.refs import ChatKind, ChatRef
from core.channels.ports import Channel, Sink

__all__ = ["DRAIN_S", "MAX_WAIT_S", "PAIR_S", "PAIR_TRIES", "Claim", "LocalHost", "opened", "paired"]

#: The longest a read of the events waits for one: under any proxy's idle timeout, and short enough that a console that went away holds
#: nothing long.
MAX_WAIT_S = 25.0
#: A pairing code's life, and a claim's until the owner enrols it.
PAIR_S = 600.0
#: Messages that are not the code a code survives; past them a guesser has had their chance (32^8 codes) and the owner mints another.
PAIR_TRIES = 5
#: The longest a removed channel's client stays for the replies that were streaming when it was removed; a reply past it stops in the chat app
#: (the browser has all of it).
DRAIN_S = 120.0
#: No 0/O or 1/I: the owner types it.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True)
class Claim:
    """Who sent the pairing code, and where: the account and the place the service's PUT with `pair` enrols."""

    user_id: str
    name: str
    chat: ChatRef
    until: float


@dataclass
class _Code:
    code: str
    until: float
    tries: int = 0


@dataclass(frozen=True)
class _Drain:
    """A removed channel whose client stays for its replies: the places it may still send into, and the timer that ends it."""

    binding: Binding
    expiry: asyncio.Task[None]


class LocalHost:
    def __init__(self, channels: Mapping[str, Channel], intake: Intake, *, now: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
        self._channels = dict(channels)
        self._now = now
        self._sleep = sleep
        #: platform -> its pending code, and the claim a code was answered with; under `_pairing`, as an SDK may deliver from its thread.
        self._codes: dict[str, _Code] = {}
        self._claims: dict[str, Claim] = {}
        self._pairing = threading.Lock()
        self._intake = intake
        self._live: dict[str, Identity] = {}
        #: platform -> why its live client ended for good (`StatusKind.CLOSED`), until the next connect.
        self._closed: dict[str, str] = {}
        #: platform -> its removed client while replies finish (`remove`): not live to a Check or a pairing, and nobody in it is obeyed.
        self._draining: dict[str, _Drain] = {}
        self._waiting: set[asyncio.Future[None]] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        intake.on_keep = self._wake

    @property
    def platforms(self) -> tuple[str, ...]:
        return tuple(sorted(self._channels))

    async def connect(self, binding: Binding, secret: Secret) -> Identity:
        """Enrol `binding` and connect its platform's adapter to the intake, tearing down a live client first: one per platform."""
        channel = self._channels[binding.platform]
        async with self._lock(binding.platform):
            await self._end_drain(binding.platform)
            # THE OWNER'S DM IS PINNED BEFORE ANY DM IS THEIRS: a reconnect for the same owner keeps the pin the client before named (none,
            # where the platform names none); a first connect shuts DMs until the platform names their DM, then binds what it named.
            before = self._live.get(binding.platform)
            same = before is not None and self._owner(binding.platform) == binding.owner_id
            self._intake.bind(replace(binding, dm_chat=before.owner_dm) if same and before is not None else replace(binding, dm=False))
            self._closed.pop(binding.platform, None)
            try:
                identity = await channel.connect(secret, self._watch(binding.platform), is_reconnect=before is not None,
                                                 owner_id=binding.owner_id if binding.dm else "")
            except BaseException:
                self._intake.bind(binding)          # no client is live to deliver anything; the binding reads as enrolled
                raise
            self._intake.bind(replace(binding, dm_chat=identity.owner_dm))
            self._live[binding.platform] = identity
            return identity

    def _owner(self, platform: str) -> str:
        bound = self._intake.binding(platform)
        return bound.owner_id if bound is not None else ""

    def live(self, platform: str) -> Identity | None:
        """The identity of `platform`'s client while it is live, or None: never connected, disconnected, or closed for good. Asks
        the platform nothing, so a Check of a live client never identifies again (Discord resets a token after 1,000 identifies a day)."""
        return None if platform in self._closed else self._live.get(platform)

    def _watch(self, platform: str) -> Sink:
        """The intake's sink, noting a client that closed for good so the card shows it closed, with why, and not live."""
        into = self._intake.sink_for(platform)

        def sink(event: Event) -> None:
            if isinstance(event, Status) and event.kind is StatusKind.CLOSED and event.platform == platform and platform in self._live:
                self._closed[platform] = event.detail or "the client closed"
            if isinstance(event, Inbound) and event.chat.platform == platform and self._answers_code(platform, event):
                return
            into(event)
        return sink

    def pair(self, platform: str) -> str:
        """A new code for `platform`'s live bot, replacing any code or claim before it: single use, `PAIR_S` long, dead after `PAIR_TRIES`
        other messages from anyone but the owner. LookupError when no bot is live to receive it."""
        if self.live(platform) is None:
            raise LookupError(platform)
        code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        with self._pairing:
            self._claims.pop(platform, None)
            self._codes[platform] = _Code(code, self._now() + PAIR_S)
        return code

    def claimed(self, platform: str) -> Claim | None:
        with self._pairing:
            claim = self._claims.get(platform)
            return claim if claim is not None and self._now() < claim.until else None

    def pairing(self, platform: str) -> dict | None:
        """What Settings shows of a pairing: how long is left and who answered the code. Never the code."""
        now, claim = self._now(), self.claimed(platform)
        with self._pairing:
            code = self._codes.get(platform)
        until = claim.until if claim is not None else code.until if code is not None and now < code.until else None
        if until is None:
            return None
        place = None if claim is None else "dm" if claim.chat.kind is ChatKind.DM else "channel"
        return {"expires_s": round(until - now),
                "claimed": None if claim is None else {"user_id": claim.user_id, "name": claim.name, "place": place}}

    def _unpair(self, platform: str) -> None:
        with self._pairing:
            self._codes.pop(platform, None)
            self._claims.pop(platform, None)

    def _answers_code(self, platform: str, event: Inbound) -> bool:
        """Whether `event` is the pending code (held as the claim, and so not delivered); a message from anyone but the owner that is not
        spends one of the code's tries."""
        if event.sender.is_bot or event.sender.is_webhook:
            return False
        with self._pairing:
            pending = self._codes.get(platform)
            if pending is None:
                return False
            if self._now() >= pending.until:
                del self._codes[platform]
                return False
            if re.sub(r"[^A-Z0-9]", "", event.text.upper()) == pending.code:
                del self._codes[platform]
                self._claims[platform] = Claim(event.sender.user_id, event.sender.name[:64], event.chat, self._now() + PAIR_S)
                return True
            if event.sender.user_id != self._owner(platform):
                pending.tries += 1
                if pending.tries >= PAIR_TRIES:
                    del self._codes[platform]
            return False

    async def disconnect(self, platform: str) -> None:
        self._unpair(platform)
        async with self._lock(platform):
            self._intake.unbind(platform)
            await self._close(platform)

    async def remove(self, platform: str, *, drain: bool) -> None:
        """The owner removed `platform`: nobody is obeyed from this call on (the binding goes, so every event is a drop). With `drain` and a live
        client, the client stays for the replies already streaming, into the enrolled places alone, until `drained` or `DRAIN_S`; otherwise it closes
        now. A removal while one is draining keeps that drain."""
        self._unpair(platform)
        async with self._lock(platform):
            binding = self._intake.binding(platform)
            self._intake.unbind(platform)
            if drain and platform in self._draining:
                return
            if drain and binding is not None and self.live(platform) is not None:
                self._live.pop(platform, None)
                self._draining[platform] = _Drain(binding, asyncio.get_running_loop().create_task(self._expire(platform)))
                return
            await self._close(platform)

    async def drained(self, platform: str) -> bool:
        """The console has finished every reply that was streaming when `platform` was removed: the client closes. False when none was staying."""
        async with self._lock(platform):
            return await self._end_drain(platform)

    async def _expire(self, platform: str) -> None:
        await self._sleep(DRAIN_S)
        await self.drained(platform)

    async def _end_drain(self, platform: str) -> bool:
        """Under `platform`'s lock: close the removed client that is staying for replies, if one is."""
        drain = self._draining.pop(platform, None)
        if drain is None:
            return False
        if drain.expiry is not asyncio.current_task():
            drain.expiry.cancel()
        await self._channels[platform].disconnect()
        return True

    async def _close(self, platform: str) -> None:
        """Under `platform`'s lock: the client of `platform`, live or staying for replies, closed."""
        self._closed.pop(platform, None)
        await self._end_drain(platform)
        if self._live.pop(platform, None) is not None:
            await self._channels[platform].disconnect()

    def _lock(self, platform: str) -> asyncio.Lock:
        return self._locks.setdefault(platform, asyncio.Lock())

    async def close(self) -> None:
        for platform in list({*self._live, *self._draining}):
            with contextlib.suppress(Exception):
                await self.disconnect(platform)

    async def enrolled(self) -> tuple[Enrolled, ...]:
        out = []
        for platform, channel in sorted(self._channels.items()):
            binding = self._intake.binding(platform)
            if binding is not None:
                identity, closed = self._live.get(platform), self._closed.get(platform, "")
                out.append(Enrolled(binding, channel.limits, identity is not None and not closed, identity, closed))
        return tuple(out)

    async def events(self, after: Cursor, *, wait_s: float = 0.0) -> Events:
        got = self._intake.events(after)
        if got.items or wait_s <= 0:
            return got
        arrived: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiting.add(arrived)
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(arrived, min(wait_s, MAX_WAIT_S))
        finally:
            self._waiting.discard(arrived)
        return self._intake.events(after)

    def _wake(self) -> None:
        """Each waiting reader, on its own loop: an adapter may deliver from the thread its SDK runs on."""
        for arrived in list(self._waiting):
            arrived.get_loop().call_soon_threadsafe(_resolve, arrived)

    def _serving(self, platform: str) -> Binding | None:
        """The places an operation may go on `platform`: the enrolment while its client is live, or a removed client's for its replies."""
        if (drain := self._draining.get(platform)) is not None:
            return drain.binding
        return self._intake.binding(platform) if self.live(platform) is not None else None

    async def do(self, op: Op) -> Sent:
        platform = _platform(op)
        channel = self._channels.get(platform)
        binding = self._serving(platform)
        if channel is None or binding is None:
            return Sent(False, error_kind=ErrorKind.NOT_FOUND)
        if not enrolled_place(binding, _chat(op)).ok:
            return Sent(False, error_kind=ErrorKind.FORBIDDEN)
        try:
            return await _run(channel, op)
        except NotSupported:
            return Sent(False, error_kind=ErrorKind.UNSUPPORTED)


def _resolve(arrived: asyncio.Future[None]) -> None:
    if not arrived.done():
        arrived.set_result(None)


def _chat(op: Op) -> ChatRef:
    match op:
        case SendOp(to=to) | TypingOp(to=to) | PromptOp(to=to):
            return to
        case EditOp(msg=msg) | RetireOp(msg=msg) | ThreadOp(at=msg):
            return msg.chat


def _platform(op: Op) -> str:
    return _chat(op).platform


async def _run(channel: Channel, op: Op) -> Sent:
    match op:
        case SendOp():
            return await channel.send(op.to, op.body)
        case EditOp():
            return await channel.edit(op.msg, op.text, final=op.final)
        case TypingOp():
            return await channel.typing(op.to)
        case ThreadOp():
            return await channel.open_thread(op.at, op.title)
        case PromptOp():
            return await channel.prompt(op.to, shown(op.card, channel.limits))
        case RetireOp():
            return await channel.retire(op.msg, op.outcome)


def opened(platform: str, held: Mapping[str, Any] | None) -> tuple[Binding, Secret] | None:
    """A vault entry (`registry.entry`) as the binding and the token `connect` takes."""
    if held is None:
        return None
    binding = Binding(platform, str(held.get("owner_id") or ""), str(held.get("scope_id") or ""),
                      frozenset(str(c) for c in held.get("channel_ids") or ()), bool(held.get("dm", True)))
    return binding, Secret(str(held.get("token") or ""))


def paired(held: Mapping[str, Any], claim: Claim) -> dict[str, Any]:
    """The held token, bound to the account that sent the code: in a DM, their DMs; in a channel or its thread, that channel too."""
    room = claim.chat.kind is not ChatKind.DM
    return {**held, "owner_id": claim.user_id, "scope_id": claim.chat.scope_id if room else "",
            "channel_ids": [claim.chat.chat_id] if room else [], "dm": True}
