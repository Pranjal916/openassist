"""The Telegram channel: `Channel` over a Telegram transport, mapping only. `telegram_sdk.py` is the transport on `python-telegram-bot`, the
one module that imports it; the contract suite runs this half over a fake (`tests/channels/telegram_harness.py`).

A private chat is the DM (its id is the user's); any other chat is placed as a channel that is its own server, which the owner check drops,
since the row is DMs only (`registry.TELEGRAM.dm_only`). There are no threads. `/start <code>`, the deep link `t.me/<bot>?start=<code>` sends,
is read as the code alone. A message sent on behalf of a chat (an anonymous admin, a channel) is a webhook's; only typed words or a caption
are the owner's text, and a reply's or a forward's source is counted, never carried. **An album is one message**: its parts (one `media_group_id`,
one chat, one sender) are held until the group is quiet and given as one inbound (`domain/album.py`); a lone message is never held.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from core.channels.adapters.clock import SystemClock
from core.channels.domain.album import Albums
from core.channels.domain.card_fit import Shown
from core.channels.domain.commands import command_of
from core.channels.domain.inbound import Answer, AttachmentMeta, Inbound, Outside, Sender, Status, StatusKind
from core.channels.domain.outbound import Body, ChoiceStyle, ErrorKind, OutFile, Sent
from core.channels.domain.platform import Identity, NotSupported, Secret
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from core.channels.ports import Clock, Sink
from core.channels.registry import TELEGRAM

__all__ = ["CUSTOM_ID", "LIMITS", "PLATFORM", "Button", "Listener", "Me", "Note", "Refused", "Tap", "TelegramChannel", "Transport",
           "answer_of", "chat_of", "inbound_of", "make"]

log = logging.getLogger(__name__)

PLATFORM = TELEGRAM.platform
LIMITS = TELEGRAM.limits
#: A button's callback data is this and the nonce it names (Telegram allows 64 bytes).
CUSTOM_ID = "oa:"
_START = re.compile(r"/start(?:@\w+)?\s+(\S+)\s*", re.IGNORECASE)


@dataclass(frozen=True)
class Note:
    """A message as polled, in plain ids. `private` is a 1:1 chat with the bot; `on_behalf` a message sent as a chat, not a user."""

    message_id: str
    chat_id: str
    author_id: str
    content: str
    private: bool = True
    author_name: str = ""
    author_bot: bool = False
    on_behalf: bool = False
    replied: bool = False
    forwarded: bool = False
    attachments: tuple[AttachmentMeta, ...] = ()
    created_ms: int = 0
    #: Telegram's album id; empty for a message sent alone.
    media_group_id: str = ""


@dataclass(frozen=True)
class Tap:
    """A press of an inline button: its callback data, who pressed it, and the message it is on."""

    data: str
    user_id: str
    chat_id: str
    message_id: str
    private: bool = True
    user_name: str = ""
    user_bot: bool = False


@dataclass(frozen=True)
class Me:
    """Who the bot is (`getMe`). No token."""

    bot_user_id: str
    username: str
    bot_name: str


@dataclass(frozen=True)
class Button:
    data: str
    label: str
    style: ChoiceStyle


class Refused(Exception):  # noqa: N818 - the name is what Telegram did
    """Telegram did not do it: the kind of failure, and for a rate limit the wait it asked for. Never the SDK's text."""

    def __init__(self, kind: ErrorKind, retry_after_s: float | None = None) -> None:
        super().__init__(kind.value)
        self.kind = kind
        self.retry_after_s = retry_after_s


class Listener(Protocol):
    def message(self, note: Note) -> None: ...

    def tap(self, tap: Tap) -> None: ...

    def status(self, kind: StatusKind, detail: str) -> None: ...


class Transport(Protocol):
    """One bot client, polling: started once (`getMe`, then the poll), closed once. Every send is to a chat id and raises `Refused`."""

    async def start(self, token: str, listener: Listener, *, resume: bool = False) -> Me: ...

    async def close(self) -> None: ...

    async def send(self, chat_id: str, text: str, *, file: OutFile | None = None, reply_to: str | None = None,
                   buttons: tuple[Button, ...] = ()) -> str: ...

    async def edit(self, chat_id: str, message_id: str, text: str) -> None: ...

    async def retire(self, chat_id: str, message_id: str, outcome: str) -> None:
        """Take every button off the message and say `outcome` under it."""
        ...

    async def typing(self, chat_id: str) -> None: ...


def chat_of(chat_id: str, private: bool) -> ChatRef:
    return ChatRef(PLATFORM, ChatKind.DM, chat_id) if private else ChatRef(PLATFORM, ChatKind.CHANNEL, chat_id, chat_id)


def inbound_of(note: Note) -> Inbound:
    text = (start.group(1) if (start := _START.fullmatch(note.content)) else note.content)
    kinds = tuple(k for k, on in (("reply", note.replied), ("forward", note.forwarded)) if on)
    sender = Sender(note.author_id, note.author_name, is_bot=note.author_bot, is_webhook=note.on_behalf)
    return Inbound(note.message_id, sender, chat_of(note.chat_id, note.private), text, sent_ms=note.created_ms,
                   outside=Outside(len(kinds), kinds), attachments=note.attachments, command=command_of(text))


def answer_of(tap: Tap) -> Answer | None:
    """A press on one of this product's buttons; None for any other callback data."""
    if not tap.data.startswith(CUSTOM_ID) or len(tap.data) == len(CUSTOM_ID):
        return None
    sender = Sender(tap.user_id, tap.user_name, is_bot=tap.user_bot)
    return Answer(tap.data[len(CUSTOM_ID):], sender, MessageRef(chat_of(tap.chat_id, tap.private), tap.message_id))


class _ToSink:
    """Every note and tap mapped and handed to the sink. A mapping that fails drops that one item. A note with a `media_group_id` is held with
    the rest of its album and goes out as one inbound once the album is quiet (`Albums`); `clock` times the wait."""

    def __init__(self, sink: Sink, clock: Clock) -> None:
        self._sink, self._clock = sink, clock
        self._albums = Albums()
        self._flusher: asyncio.Task[None] | None = None

    def message(self, note: Note) -> None:
        try:
            inbound = inbound_of(note)
            if not note.media_group_id:
                self._sink(inbound)
                return
            self._albums.hold((note.chat_id, note.author_id, note.media_group_id), inbound, self._clock.now())
            if self._flusher is None or self._flusher.done():
                self._flusher = asyncio.get_running_loop().create_task(self._flush())
        except Exception:                                                # noqa: BLE001 - one bad item never stops the poll
            log.exception("telegram: a message was not mapped")

    async def _flush(self) -> None:
        """Give each album once its window closes; a part that came meanwhile moves the wait on, so this ends only with nothing held."""
        while (wake := self._albums.wake_s()) is not None:
            if (wait := wake - self._clock.now()) > 0:
                await self._clock.sleep(wait)
            for album in self._albums.due(self._clock.now()):
                try:
                    self._sink(album)
                except Exception:                                        # noqa: BLE001
                    log.exception("telegram: an album was not delivered")

    def close(self, *, give: bool = False) -> None:
        """The client is gone. On a Remove or a new token what is still held was never the owner's to have answered, so none of it goes out; on a
        reconnect (`give`) it goes out now, as Telegram already counts those updates delivered and will not send them again."""
        if self._flusher is not None:
            self._flusher.cancel()
        for album in self._albums.drop() if give else ():
            try:
                self._sink(album)
            except Exception:                                            # noqa: BLE001
                log.exception("telegram: an album was not delivered")

    def tap(self, tap: Tap) -> None:
        try:
            if (answer := answer_of(tap)) is not None:
                self._sink(answer)
        except Exception:                                                # noqa: BLE001
            log.exception("telegram: a press was not mapped")

    def status(self, kind: StatusKind, detail: str) -> None:
        self._sink(Status(PLATFORM, kind, detail))


class TelegramChannel:
    """`Channel` for Telegram. `transport` makes one client per connect; a connect closes the one before it first."""

    platform = PLATFORM
    limits = LIMITS

    def __init__(self, transport: Callable[[], Transport], clock: Clock | None = None) -> None:
        self._make = transport
        self._clock = clock or SystemClock()
        self._live: Transport | None = None
        self._sink: Sink | None = None
        self._listener: _ToSink | None = None

    async def connect(self, secret: Secret, sink: Sink, *, is_reconnect: bool = False, owner_id: str = "") -> Identity:
        """A private chat's id is its user's, so the owner's DM is named without asking Telegram."""
        await self._close(give=is_reconnect)
        transport, listener = self._make(), _ToSink(sink, self._clock)
        try:
            me = await transport.start(secret.reveal(), listener, resume=is_reconnect)
        except BaseException:
            listener.close()
            await transport.close()
            raise
        self._live, self._sink, self._listener = transport, sink, listener
        sink(Status(PLATFORM, StatusKind.RESUMED if is_reconnect else StatusKind.CONNECTED))
        return Identity(me.bot_user_id, me.username, me.bot_name, owner_dm=owner_id)

    async def disconnect(self) -> None:
        sink = self._sink
        await self._close()
        if sink is not None:
            sink(Status(PLATFORM, StatusKind.DISCONNECTED))

    async def _close(self, *, give: bool = False) -> None:
        live, listening, self._live, self._sink, self._listener = self._live, self._listener, None, None, None
        if listening is not None:
            listening.close(give=give)
        if live is not None:
            await live.close()

    async def send(self, to: ChatRef, body: Body) -> Sent:
        if len(body.text) > LIMITS.max_chars:
            return Sent(False, error_kind=ErrorKind.TOO_LONG)
        reply = body.reply_to.message_id if body.reply_to is not None and body.reply_to.chat == to else None
        try:
            made = await self._client().send(to.chat_id, body.text, file=body.file, reply_to=reply)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, MessageRef(to, made))

    async def edit(self, msg: MessageRef, text: str, *, final: bool) -> Sent:
        if len(text) > LIMITS.max_chars:
            return Sent(False, error_kind=ErrorKind.TOO_LONG)
        try:
            await self._client().edit(msg.chat.chat_id, msg.message_id, text)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, msg)

    async def typing(self, to: ChatRef) -> Sent:
        try:
            await self._client().typing(to.chat_id)
        except Refused as refused:
            return _failed(refused)
        return Sent(True)

    async def open_thread(self, at: MessageRef, title: str) -> Sent:
        raise NotSupported("the Telegram channel answers DMs, which have no threads")

    async def prompt(self, to: ChatRef, view: Shown) -> Sent:
        buttons = tuple(Button(CUSTOM_ID + c.nonce, c.label, c.style) for c in view.choices)
        try:
            made = await self._client().send(to.chat_id, view.text, buttons=buttons)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, MessageRef(to, made))

    async def retire(self, msg: MessageRef, outcome: str) -> Sent:
        try:
            await self._client().retire(msg.chat.chat_id, msg.message_id, outcome)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, msg)

    def _client(self) -> Transport:
        if self._live is None:
            raise Refused(ErrorKind.TRANSIENT)
        return self._live


def _failed(refused: Refused) -> Sent:
    return Sent(False, error_kind=refused.kind, retry_after_s=refused.retry_after_s)


def make(proxy: str | None) -> TelegramChannel:
    """The registry's entry (`registry.TELEGRAM.adapter`): each client on `python-telegram-bot` through `proxy`, the service's egress proxy."""
    from core.channels.adapters.telegram_sdk import PtbTransport          # the SDK half imports this module

    return TelegramChannel(lambda: PtbTransport(proxy=proxy))
