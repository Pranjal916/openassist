"""The Discord channel: `Channel` over a Discord transport, mapping only.

Two halves. This one is the adapter and its mapping, free of the SDK: a gateway message arrives as a `Note` and a button press as a `Tap`
(plain ids as strings), and each becomes an `Inbound` or an `Answer` with Discord's ids, handed to the sink whoever sent it. Whose words they
are is decided past the sink (`app/intake.py`), never here. The other half, `discord_sdk.py`, is the only module that imports `discord.py`:
it turns the SDK's objects into notes and taps and runs the sends; the contract suite runs this half over a fake transport
(`tests/channels/discord_harness.py`).

Discord's places map onto `ChatRef` as: a DM is its DM channel (no server); a channel is the channel in its server; a thread is the thread
under its parent channel (`chat_id` the parent, `thread_id` the thread), which is where every send to it goes.

Only the typed words are the owner's text: a reply's quoted message and a forward's copied one are counted as outside and never carried; a
file is named and not read. A link preview (an embed) is Discord's rendering of the owner's own words and is neither.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from core.channels.domain.card_fit import Shown
from core.channels.domain.commands import command_of
from core.channels.domain.inbound import Answer, AttachmentMeta, Inbound, Outside, Sender, Status, StatusKind
from core.channels.domain.outbound import Body, ChoiceStyle, ErrorKind, OutFile, Sent
from core.channels.domain.platform import Identity, NotSupported, Secret
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from core.channels.ports import Sink
from core.channels.registry import DISCORD

__all__ = ["CUSTOM_ID", "HOSTS", "INTENTS", "LIMITS", "PLATFORM", "Button", "DiscordChannel", "Listener", "Me", "Note", "Refused", "Tap",
           "Transport", "answer_of", "chat_of", "inbound_of", "make"]

log = logging.getLogger(__name__)

PLATFORM = DISCORD.platform
#: Every host the SDK reaches (the row's, `core/channels/registry.py`); the channels egress list holds them (`tests/deploy/test_smokescreen.py`).
HOSTS = DISCORD.hosts + DISCORD.globs
LIMITS = DISCORD.limits
#: A thread's name is at most 100 characters.
THREAD_NAME = 100
#: A button's custom id is this and the nonce it names, nothing else: a press names one request.
CUSTOM_ID = "oa:"
#: What the client asks the gateway for: the servers it is in, the messages in them and in DMs, and their words. Message content is the
#: privileged one, switched on in the developer portal (`docs/manual/discord.md`); presence and members are never asked.
INTENTS = ("guilds", "guild_messages", "dm_messages", "message_content")


@dataclass(frozen=True)
class Note:
    """A message as the gateway delivered it, in plain ids. `channel_id` is where it was posted (a thread's own id inside a thread);
    `parent_id` is a thread's channel. `guild_id` is empty in a DM. `content` is only what the author typed."""

    message_id: str
    author_id: str
    channel_id: str
    content: str
    author_name: str = ""
    author_bot: bool = False
    webhook: bool = False
    guild_id: str = ""
    parent_id: str = ""
    is_thread: bool = False
    replied: bool = False
    forwarded: bool = False
    attachments: tuple[AttachmentMeta, ...] = ()
    created_ms: int = 0


@dataclass(frozen=True)
class Tap:
    """A press of a button: its custom id, who pressed it, and the message it is on, placed as a `Note` is."""

    custom_id: str
    user_id: str
    channel_id: str
    message_id: str
    user_name: str = ""
    user_bot: bool = False
    guild_id: str = ""
    parent_id: str = ""
    is_thread: bool = False


@dataclass(frozen=True)
class Me:
    """Who the bot is once the gateway is ready. No token."""

    bot_user_id: str
    application_id: str
    bot_name: str
    guild_ids: tuple[str, ...] = ()
    intents: tuple[str, ...] = ()
    owner_dm: str = ""


@dataclass(frozen=True)
class Button:
    custom_id: str
    label: str
    style: ChoiceStyle


class Refused(Exception):  # noqa: N818 - the name is what Discord did
    """Discord did not do it: the kind of failure, and for a rate limit the wait it asked for. Never the SDK's text."""

    def __init__(self, kind: ErrorKind, retry_after_s: float | None = None) -> None:
        super().__init__(kind.value)
        self.kind = kind
        self.retry_after_s = retry_after_s


class Listener(Protocol):
    """What a transport tells the adapter: each message, each press, and a change in its gateway connection."""

    def message(self, note: Note) -> None: ...

    def tap(self, tap: Tap) -> None: ...

    def status(self, kind: StatusKind, detail: str) -> None: ...


class Transport(Protocol):
    """One Discord client: started once, closed once. Every send is to a channel id (a DM, a channel or a thread) and raises `Refused`.
    `resume` says the adapter is reconnecting the same enrolment; a transport that can resume a gateway session replays what it missed."""

    async def start(self, token: str, listener: Listener, *, resume: bool = False, owner_id: str = "") -> Me:
        """With `owner_id`, `Me.owner_dm` is that user's DM channel with the bot, as Discord names it; a start that cannot name it fails."""
        ...

    async def close(self) -> None: ...

    async def send(self, channel_id: str, text: str, *, file: OutFile | None = None, reply_to: str | None = None,
                   buttons: tuple[Button, ...] = ()) -> str:
        """Post a message; its id."""
        ...

    async def edit(self, channel_id: str, message_id: str, text: str) -> None: ...

    async def retire(self, channel_id: str, message_id: str, outcome: str) -> None:
        """Take every button off the message and add `outcome` under its words."""
        ...

    async def typing(self, channel_id: str) -> None: ...

    async def thread(self, channel_id: str, message_id: str, name: str) -> str:
        """Open a thread on a message in a server channel; the thread's id."""
        ...


def chat_of(guild_id: str, channel_id: str, parent_id: str = "", is_thread: bool = False) -> ChatRef:
    if not guild_id:
        return ChatRef(PLATFORM, ChatKind.DM, channel_id)
    if is_thread:
        return ChatRef(PLATFORM, ChatKind.THREAD, parent_id, guild_id, channel_id)
    return ChatRef(PLATFORM, ChatKind.CHANNEL, channel_id, guild_id)


def inbound_of(note: Note) -> Inbound:
    kinds = tuple(k for k, on in (("reply", note.replied), ("forward", note.forwarded)) if on)
    sender = Sender(note.author_id, note.author_name, is_bot=note.author_bot, is_webhook=note.webhook)
    return Inbound(note.message_id, sender, chat_of(note.guild_id, note.channel_id, note.parent_id, note.is_thread), note.content,
                   sent_ms=note.created_ms, outside=Outside(len(kinds), kinds), attachments=note.attachments, command=command_of(note.content))


def answer_of(tap: Tap) -> Answer | None:
    """A press on one of this product's buttons; None for any other custom id."""
    if not tap.custom_id.startswith(CUSTOM_ID) or len(tap.custom_id) == len(CUSTOM_ID):
        return None
    sender = Sender(tap.user_id, tap.user_name, is_bot=tap.user_bot)
    chat = chat_of(tap.guild_id, tap.channel_id, tap.parent_id, tap.is_thread)
    return Answer(tap.custom_id[len(CUSTOM_ID):], sender, MessageRef(chat, tap.message_id))


def _target(chat: ChatRef) -> str:
    """The channel id a send to `chat` goes to: the thread inside one, else the DM or the channel."""
    return chat.thread_id or chat.chat_id


class _ToSink:
    """The transport's listener: every note and tap mapped and handed to the sink. A mapping that fails drops that one item."""

    def __init__(self, sink: Sink) -> None:
        self._sink = sink

    def message(self, note: Note) -> None:
        try:
            self._sink(inbound_of(note))
        except Exception:                                                # noqa: BLE001 - one bad item never stops the gateway
            log.exception("discord: a message was not mapped")

    def tap(self, tap: Tap) -> None:
        try:
            answer = answer_of(tap)
            if answer is not None:
                self._sink(answer)
        except Exception:                                                # noqa: BLE001
            log.exception("discord: a press was not mapped")

    def status(self, kind: StatusKind, detail: str) -> None:
        self._sink(Status(PLATFORM, kind, detail))


class DiscordChannel:
    """`Channel` for Discord. `transport` makes one client per connect; a connect closes the one before it first, so one is ever live."""

    platform = PLATFORM
    limits = LIMITS

    def __init__(self, transport: Callable[[], Transport]) -> None:
        self._make = transport
        self._live: Transport | None = None
        self._sink: Sink | None = None

    async def connect(self, secret: Secret, sink: Sink, *, is_reconnect: bool = False, owner_id: str = "") -> Identity:
        await self._close()
        transport = self._make()
        try:
            me = await transport.start(secret.reveal(), _ToSink(sink), resume=is_reconnect, owner_id=owner_id)
        except BaseException:
            await transport.close()
            raise
        self._live, self._sink = transport, sink
        sink(Status(PLATFORM, StatusKind.RESUMED if is_reconnect else StatusKind.CONNECTED))
        return Identity(me.bot_user_id, me.application_id, me.bot_name, me.guild_ids, me.intents, me.owner_dm)

    async def disconnect(self) -> None:
        sink = self._sink
        await self._close()
        if sink is not None:
            sink(Status(PLATFORM, StatusKind.DISCONNECTED))

    async def _close(self) -> None:
        live, self._live, self._sink = self._live, None, None
        if live is not None:
            await live.close()

    async def send(self, to: ChatRef, body: Body) -> Sent:
        if len(body.text) > LIMITS.max_chars:
            return Sent(False, error_kind=ErrorKind.TOO_LONG)
        reply = body.reply_to.message_id if body.reply_to is not None and body.reply_to.chat == to else None
        try:
            made = await self._client().send(_target(to), body.text, file=body.file, reply_to=reply)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, MessageRef(to, made))

    async def edit(self, msg: MessageRef, text: str, *, final: bool) -> Sent:
        if len(text) > LIMITS.max_chars:
            return Sent(False, error_kind=ErrorKind.TOO_LONG)
        try:
            await self._client().edit(_target(msg.chat), msg.message_id, text)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, msg)

    async def typing(self, to: ChatRef) -> Sent:
        try:
            await self._client().typing(_target(to))
        except Refused as refused:
            return _failed(refused)
        return Sent(True)

    async def open_thread(self, at: MessageRef, title: str) -> Sent:
        if at.chat.kind is not ChatKind.CHANNEL:
            raise NotSupported("Discord opens a thread on a server channel's message, never in a DM or inside a thread")
        name = (" ".join(title.split()) or "Conversation")[:THREAD_NAME]
        try:
            made = await self._client().thread(at.chat.chat_id, at.message_id, name)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, chat=ChatRef(PLATFORM, ChatKind.THREAD, at.chat.chat_id, at.chat.scope_id, made))

    async def prompt(self, to: ChatRef, view: Shown) -> Sent:
        buttons = tuple(Button(CUSTOM_ID + c.nonce, c.label, c.style) for c in view.choices)
        try:
            made = await self._client().send(_target(to), view.text, buttons=buttons)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, MessageRef(to, made))

    async def retire(self, msg: MessageRef, outcome: str) -> Sent:
        try:
            await self._client().retire(_target(msg.chat), msg.message_id, outcome)
        except Refused as refused:
            return _failed(refused)
        return Sent(True, msg)

    def _client(self) -> Transport:
        if self._live is None:
            raise Refused(ErrorKind.TRANSIENT)
        return self._live


def _failed(refused: Refused) -> Sent:
    return Sent(False, error_kind=refused.kind, retry_after_s=refused.retry_after_s)


def make(proxy: str | None) -> DiscordChannel:
    """The registry's entry (`registry.DISCORD.adapter`): Discord, each client on `discord.py` through `proxy`, the channels service's egress proxy."""
    from core.channels.adapters.discord_sdk import DiscordPyTransport          # the SDK half imports this module

    return DiscordChannel(lambda: DiscordPyTransport(proxy=proxy))
