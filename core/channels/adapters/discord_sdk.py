"""The Discord transport on the official SDK, `discord.py` (pinned in `uv.lock`): the one module that imports it, lazily, so nothing that
only names the Discord adapter loads it. Its gateway client does the identify, heartbeat, resume with backoff and the per-route rate-limit
buckets; this file only turns its objects into `Note`s and `Tap`s and runs the six sends (`adapters/discord.py`, `Transport`).

- **Proxy.** Every request and the gateway's websocket go through `proxy` (the channels service's smokescreen, `OPENASSIST_EGRESS_PROXY`), whose host list
  holds `discord.HOSTS` alone for Discord. With no proxy given (the variable unset, outside compose) the SDK connects directly.
- **Rate limits.** The SDK waits out a bucket up to `SDK_WAIT_S`; past that it raises `RateLimited`, which is a `rate_limited` answer with
  the wait it asked for, never a longer sleep here.
- **What is sent.** Mentions are off on every send (`AllowedMentions.none()`) and link previews are suppressed, so an answer pings nobody
  and makes Discord fetch no URL in it. A card's buttons carry `oa:<nonce>` and are never registered with the SDK's view store, so a press
  reaches `on_interaction` alone, which acknowledges it at once and hands it on.
- **What is read.** A default message or a reply, from anyone but the bot itself, never in a group DM; its typed words, whether it replies to or forwards
  another message (counted, never carried), and its files' names. A message in a channel the SDK has not cached is placed as a channel, so a
  thread it cannot name fails the owner check rather than passing it.
- **Errors** become `Refused` with a kind; the SDK's own text never leaves this file.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
from typing import Any

from core.channels.adapters.discord import CUSTOM_ID, INTENTS, Button, Listener, Me, Note, Refused, Tap
from core.channels.domain.inbound import AttachmentMeta, StatusKind
from core.channels.domain.outbound import ChoiceStyle, ErrorKind, OutFile
from core.channels.domain.platform import BadToken

__all__ = ["READY_S", "SDK_WAIT_S", "DiscordPyTransport", "make_client", "note_of", "tap_of"]

log = logging.getLogger(__name__)

#: The longest the SDK waits out a rate limit before it answers `RateLimited` (its floor is 30 s); `domain/ratelimit.MAX_WAIT_S` caps the
#: wait above it.
SDK_WAIT_S = 30.0
#: How long a start waits for the gateway's READY before it gives up.
READY_S = 30.0
#: A thread opened on a message archives after a day without a message; a new message reopens it.
ARCHIVE_MIN = 1440
#: Discord's error code for a thread opened on a message that already has one.
THREAD_EXISTS = 160004


def _sdk() -> Any:
    import discord  # noqa: PLC0415 - lazily, so only a live Discord client loads the SDK

    discord.VoiceClient.warn_nacl = discord.VoiceClient.warn_dave = False      # no voice is ever used: its missing extras are not news
    return discord


def _intents() -> Any:
    discord = _sdk()
    intents = discord.Intents.none()
    for name in INTENTS:
        setattr(intents, name, True)
    return intents


def note_of(message: Any, known: Any = None) -> Note | None:
    """A gateway message as a `Note`, or None for what is not a person's message (a system line such as a pin or a thread opened) and for
    a group DM. `known` is the client's own record of the channel: the SDK places every message without a server in a 1:1 DM channel, so
    a group DM is told by the channel the client has seen created."""
    discord = _sdk()
    if message.type not in (discord.MessageType.default, discord.MessageType.reply):
        return None
    channel = message.channel
    if _group(channel) or _group(known):
        return None
    is_thread = isinstance(channel, discord.Thread)
    guild_id = message.guild.id if message.guild is not None else getattr(channel, "guild_id", None)
    files = tuple(AttachmentMeta(str(a.filename), int(a.size or 0), str(a.content_type or "")) for a in message.attachments)
    return Note(str(message.id), str(message.author.id), str(channel.id), message.content or "", author_name=str(message.author.name),
                author_bot=bool(message.author.bot), webhook=message.webhook_id is not None, guild_id=str(guild_id) if guild_id else "",
                parent_id=str(channel.parent_id) if is_thread and channel.parent_id else "", is_thread=is_thread,
                replied=message.type is discord.MessageType.reply or message.reference is not None and not message.message_snapshots,
                forwarded=bool(message.message_snapshots), attachments=files,
                created_ms=int(message.created_at.timestamp() * 1000))


def tap_of(interaction: Any) -> Tap | None:
    """A press of one of this product's buttons as a `Tap`, or None for any other interaction."""
    discord = _sdk()
    if interaction.type is not discord.InteractionType.component or interaction.message is None:
        return None
    custom_id = str((interaction.data or {}).get("custom_id") or "")
    if not custom_id.startswith(CUSTOM_ID):
        return None
    channel = interaction.channel
    if _group(channel):
        return None
    is_thread = isinstance(channel, discord.Thread)
    return Tap(custom_id, str(interaction.user.id), str(interaction.channel_id), str(interaction.message.id), str(interaction.user.name),
               bool(interaction.user.bot), str(interaction.guild_id or ""),
               str(channel.parent_id) if is_thread and channel.parent_id else "", is_thread)


def _group(channel: Any) -> bool:
    """A group DM: every member reads what is posted there, so it is never the owner's private DM, and nothing in it is read."""
    return isinstance(channel, _sdk().GroupChannel)


class _Gateway:
    """The client's event handlers: what the gateway delivers, told to the listener. Each is registered by its name (`on_message`, ...)."""

    def __init__(self, client: Any, listener: Listener) -> None:
        self._client, self._listener = client, listener
        self.ready = asyncio.Event()

    async def on_ready(self) -> None:
        if self.ready.is_set():
            self._listener.status(StatusKind.RESUMED, "new gateway session")
        self.ready.set()

    async def on_resumed(self) -> None:
        self._listener.status(StatusKind.RESUMED, "gateway resumed")

    async def on_disconnect(self) -> None:
        if self.ready.is_set():
            self._listener.status(StatusKind.DISCONNECTED, "gateway closed")

    async def on_message(self, message: Any) -> None:
        me = self._client.user
        if me is not None and message.author.id == me.id:
            return
        note = note_of(message, self._client.get_channel(message.channel.id))
        if note is not None:
            self._listener.message(note)

    async def on_interaction(self, interaction: Any) -> None:
        tap = tap_of(interaction)
        if tap is None:
            return
        try:
            await interaction.response.defer()                     # within Discord's 3 seconds, whoever pressed
        except Exception as exc:                                   # noqa: BLE001 - an acknowledgement lost is a spinner, never a lost press
            log.warning("discord: a press was not acknowledged (%s)", type(exc).__name__)
        self._listener.tap(tap)


def make_client(listener: Listener, *, proxy: str | None = None) -> Any:
    """A `discord.Client` that tells `listener` what the gateway delivers (`oa_gateway.ready` is set on READY). Not logged in:
    `DiscordPyTransport.start` does that."""
    discord = _sdk()
    client = discord.Client(intents=_intents(), proxy=proxy, max_ratelimit_timeout=SDK_WAIT_S, allowed_mentions=discord.AllowedMentions.none(),
                            chunk_guilds_at_startup=False)
    client.oa_gateway = gateway = _Gateway(client, listener)
    for handler in (gateway.on_ready, gateway.on_resumed, gateway.on_disconnect, gateway.on_message, gateway.on_interaction):
        client.event(handler)
    return client


def refused(exc: BaseException) -> Refused:
    """The SDK's exception as a kind of failure. Never its text."""
    discord = _sdk()
    if isinstance(exc, discord.RateLimited):
        return Refused(ErrorKind.RATE_LIMITED, float(exc.retry_after))
    if isinstance(exc, discord.Forbidden):
        return Refused(ErrorKind.FORBIDDEN)
    if isinstance(exc, discord.NotFound):
        return Refused(ErrorKind.NOT_FOUND)
    if isinstance(exc, discord.HTTPException):
        if exc.status == 429:
            return Refused(ErrorKind.RATE_LIMITED)
        if 400 <= exc.status < 500:
            return Refused(ErrorKind.FORBIDDEN)
    return Refused(ErrorKind.TRANSIENT)


class DiscordPyTransport:
    """One `discord.Client`, logged in and connected by `start`, closed by `close`. A new client identifies afresh: it does not resume an
    earlier one's session, so `resume` is not used (a message sent while no client was live is not answered, design D8)."""

    def __init__(self, *, proxy: str | None = None) -> None:
        self._proxy = proxy
        self._client: Any = None
        self._running: asyncio.Task[None] | None = None
        self._closing: asyncio.Task[None] | None = None

    async def start(self, token: str, listener: Listener, *, resume: bool = False, owner_id: str = "") -> Me:
        client = self._client = make_client(listener, proxy=self._proxy)
        try:
            await client.login(token)
        except _sdk().LoginFailure:
            raise BadToken from None
        self._running = asyncio.get_running_loop().create_task(client.connect(reconnect=True))
        ready = asyncio.get_running_loop().create_task(client.oa_gateway.ready.wait())
        try:
            done, _ = await asyncio.wait({ready, self._running}, timeout=READY_S, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ready.cancel()
        if self._running in done:
            self._running.result()                                     # the gateway refused (a privileged intent off, a bad token)
            raise ConnectionError("the gateway closed before it was ready")
        if not done:
            raise TimeoutError(f"the gateway was not ready in {READY_S:.0f} s")
        owner_dm = ""
        if owner_id:                       # their DM as Discord names it: one REST call, never an identify; a failure fails the start
            try:
                owner_dm = str((await client.create_dm(_sdk().Object(id=int(owner_id)))).id)
            except Exception as exc:                                   # noqa: BLE001
                raise refused(exc) from None
        self._running.add_done_callback(lambda ended: self._ended(ended, listener))
        user = client.user
        names = tuple(n for n in INTENTS if getattr(client.intents, n))
        return Me(str(user.id), str(client.application_id or ""), str(user.name), tuple(sorted(str(g.id) for g in client.guilds)), names,
                  owner_dm)

    def _ended(self, running: asyncio.Task[None], listener: Listener) -> None:
        """The gateway ended after READY, and not by `close`: the SDK reconnects what it can, so this is for good (a token reset, an intent
        switched off). The listener is told, with why, so the card stops saying live."""
        if running is not self._running or running.cancelled():
            return
        client, self._client, self._running = self._client, None, None
        listener.status(StatusKind.CLOSED, _why(running.exception()))
        if client is not None:                                         # the dead client's session and connector closed, not leaked
            self._closing = asyncio.get_running_loop().create_task(client.close())

    async def close(self) -> None:
        client, running, self._client, self._running = self._client, self._running, None, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()
        if running is not None and not running.done():
            running.cancel()
            with contextlib.suppress(BaseException):
                await running

    def _live(self) -> Any:
        if self._client is None or self._client.is_closed():
            raise Refused(ErrorKind.TRANSIENT)
        return self._client

    async def send(self, channel_id: str, text: str, *, file: OutFile | None = None, reply_to: str | None = None,
                   buttons: tuple[Button, ...] = ()) -> str:
        discord = _sdk()
        client = self._live()
        kwargs: dict[str, Any] = {"content": text, "allowed_mentions": discord.AllowedMentions.none(), "suppress_embeds": True}
        if file is not None:
            kwargs["file"] = discord.File(io.BytesIO(file.data), filename=file.name)
        if reply_to:
            kwargs["reference"] = discord.MessageReference(message_id=int(reply_to), channel_id=int(channel_id), fail_if_not_exists=False)
        if buttons:
            kwargs["view"] = _view(buttons)
        try:
            sent = await client.get_partial_messageable(int(channel_id)).send(**kwargs)
        except Exception as exc:                                       # noqa: BLE001 - every SDK failure is a kind
            raise refused(exc) from None
        return str(sent.id)

    async def edit(self, channel_id: str, message_id: str, text: str) -> None:
        discord = _sdk()
        message = self._live().get_partial_messageable(int(channel_id)).get_partial_message(int(message_id))
        try:
            await message.edit(content=text, allowed_mentions=discord.AllowedMentions.none())
        except Exception as exc:                                       # noqa: BLE001
            raise refused(exc) from None

    async def retire(self, channel_id: str, message_id: str, outcome: str) -> None:
        discord = _sdk()
        message = self._live().get_partial_messageable(int(channel_id)).get_partial_message(int(message_id))
        try:
            shown = await message.fetch()
            await message.edit(content=f"{shown.content}\n\n{outcome}"[:2000], view=None, allowed_mentions=discord.AllowedMentions.none())
        except Exception as exc:                                       # noqa: BLE001
            raise refused(exc) from None

    async def typing(self, channel_id: str) -> None:
        try:
            await self._live().get_partial_messageable(int(channel_id)).typing()
        except Exception as exc:                                       # noqa: BLE001
            raise refused(exc) from None

    async def thread(self, channel_id: str, message_id: str, name: str) -> str:
        """The thread opened on the message. A message that has one already (a replay of the event that opened it) answers that one:
        Discord gives a thread opened on a message the message's id, and refuses a second with `THREAD_EXISTS`."""
        discord = _sdk()
        client = self._live()
        try:
            channel = client.get_channel(int(channel_id)) or await client.fetch_channel(int(channel_id))
            thread = await channel.get_partial_message(int(message_id)).create_thread(name=name, auto_archive_duration=ARCHIVE_MIN)
        except Refused:
            raise
        except discord.HTTPException as exc:
            if exc.code == THREAD_EXISTS:
                return message_id
            raise refused(exc) from None
        except Exception as exc:                                       # noqa: BLE001
            raise refused(exc) from None
        return str(thread.id)


def _why(exc: BaseException | None) -> str:
    """Why a gateway ended for good, in the owner's words. Never the SDK's text."""
    discord = _sdk()
    if exc is None:
        return "the gateway closed"
    if isinstance(exc, discord.LoginFailure):
        return "Discord refused the token: it was reset or revoked. Replace it"
    if isinstance(exc, discord.PrivilegedIntentsRequired):
        return "the Message Content intent is off in the developer portal"
    if isinstance(exc, discord.ConnectionClosed):
        return f"Discord closed the gateway (code {exc.code})"
    return f"the gateway stopped ({type(exc).__name__})"


def _view(buttons: tuple[Button, ...]) -> Any:
    """The buttons as components, stopped before they are sent: the SDK's view store never holds them, so `on_interaction` alone reads a
    press, and nothing is kept per card."""
    discord = _sdk()
    view = discord.ui.View(timeout=None)
    for b in buttons:
        style = discord.ButtonStyle.success if b.style is ChoiceStyle.APPROVE else discord.ButtonStyle.danger
        view.add_item(discord.ui.Button(style=style, label=b.label[:80], custom_id=b.custom_id))
    view.stop()
    return view
