"""The console's half of a channel: it reads the host's events, takes the owner's words into the chat door, and streams each answer back.

Owner words come from here alone: an event is the owner's only when the host's intake passed it and it passes `authority` again
against the binding the host reports, held in memory from the read to the door, never a database row. A `channel_threads` row only
says which conversation (and space) a chat is filed under (`adapters/threads.py`). The door is told the owner typed the words.

Per message: the chat's session key (`session_key`), the conversation filed under it (opened if none), then a command (`/new`,
`/stop`, `/status`) or the words: a steer into the going run, else a new turn rendered into the chat. Quoted and attached content is
named in one line and never read. A press (`Answer`) is counted and left. A follow-up turn (`core/agent/subagents/followup.py`) streams back
into the chat the conversation was last answered in (`_follow_up_here`). A removed channel finishes its replies, takes nothing new (`forget`).

The cursor carries the host's run (`Cursor.epoch`), so a restarted host is read from its start. An item that did not decode is a dead
letter: counted, read past, never read again.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter, OrderedDict
from collections.abc import Awaitable, Callable
from typing import TypeVar

from core.channels.app.deliver import deliver
from core.channels.app.render import render
from core.channels.domain.authority import authority
from core.channels.domain.enrolled import Enrolled
from core.channels.domain.inbound import Answer, Cursor, Event, Inbound, event_key
from core.channels.domain.ops import ThreadOp
from core.channels.domain.refs import ChatRef, MessageRef
from core.channels.domain.session_key import session_key
from core.channels.ports import Channel, ChannelHost, Clock, Door, Filed, Threads
from core.util.fingerprint import sha256_hex

__all__ = ["NEW", "NOT_DELIVERED", "NOTHING_RUNNING", "SEEN", "STOPPING", "Pump", "left_out"]

log = logging.getLogger(__name__)

T = TypeVar("T")

#: How many event keys the pump remembers, as the intake does: the host redelivers within minutes.
SEEN = 4096
#: The longest a read of the events waits on the host (`app/host.MAX_WAIT_S` caps it there too).
WAIT_S = 25.0
#: The pause after a read that failed (the host away, a restart), before the next.
RETRY_S = 5.0
#: A new conversation's title: the first line of what opened it, this long at most.
TITLE_CHARS = 80

NEW = "A new conversation starts here."
STOPPING = "Stopping."
NOTHING_RUNNING = "Nothing is running here."
NOT_DELIVERED = "Not delivered: the agent is not responding. Send /stop, then send this again."


def left_out(event: Inbound) -> str:
    """The one line naming what came with the message and was not read: quoted or forwarded words, and files."""
    parts = []
    if event.outside.count:
        parts.append(f"{event.outside.count} quoted or forwarded part{'s' if event.outside.count > 1 else ''} not read")
    if event.attachments:
        names = ", ".join(a.name for a in event.attachments)
        parts.append(f"{len(event.attachments)} file{'s' if len(event.attachments) > 1 else ''} not read: {names}")
    return "; ".join(parts) + "." if parts else ""


class Pump:
    def __init__(self, host: ChannelHost, door: Door, threads: Threads, clock: Clock,
                 channel_for: Callable[[Enrolled], Channel], *, wait_s: float = WAIT_S) -> None:
        self._host, self._door, self._threads, self._clock = host, door, threads, clock
        self._channel_for = channel_for
        self._wait_s = wait_s
        self.cursor = Cursor()
        self._enrolled: dict[str, Enrolled] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()
        self.drops: Counter[str] = Counter()
        #: platform -> the replies streaming to it now, keyed by their task.
        self._answering: dict[asyncio.Task[object], str] = {}
        #: The platforms the owner removed since they were last enrolled, and the reports to the host that their replies are finished.
        self._removed: set[str] = set()
        self._reports: set[asyncio.Task[object]] = set()
        # THE CHATS THIS PUMP ANSWERED IN, by conversation, newest kept: a follow-up the console starts by itself once a turn's background tasks have
        # reported runs in the chat's filed space and streams back into that chat (`_follow_up_here`).
        self._serving: OrderedDict[str, tuple[Channel, ChatRef, Filed]] = OrderedDict()
        self._loop: asyncio.AbstractEventLoop | None = None
        door.follow_ups(self._follow_up_here)

    async def run(self) -> None:
        """Read for ever. A host that is away is said once when it goes and once when it is back, never on every retry."""
        away = False
        while True:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:                                     # noqa: BLE001 - the host away is a pause, never the end
                if not away:
                    log.warning("channels: reading the host failed (%s: %s); trying every %ss", type(exc).__name__, exc, RETRY_S)
                away = True
                await self._clock.sleep(RETRY_S)
                continue
            if away:
                log.warning("channels: reading the host again")
            away = False

    async def step(self) -> None:
        """One read of the host's events, each taken in order. An answer streams on in the background (`settled` waits for it)."""
        got = await self._host.events(self.cursor, wait_s=self._wait_s)
        if got.gap:
            log.warning("channels: the host dropped events this console never read")
        if got.dead:
            self.drops["dead_letter"] += len(got.dead)
            log.warning("channels: %d event(s) from the host did not decode and were read past", len(got.dead))
        if got.items:
            self._enrolled = {e.platform: e for e in await self._host.enrolled()}
        for numbered in got.items:
            try:
                await self._take(numbered.event)
            except Exception:                                            # noqa: BLE001 - one message that failed holds up no other
                log.exception("channels: an event from the host was not taken")
            self.cursor = Cursor(got.epoch, numbered.seq)
        self.cursor = got.cursor(self.cursor)

    async def _take(self, event: Event) -> None:
        if isinstance(event, Inbound):
            await self._inbound(event)
        elif isinstance(event, Answer) and self._owners(event):
            self.drops["answer"] += 1                                    # a press decides nothing until approvals reach channels

    async def settled(self) -> None:
        """Every answer this pump is streaming, finished, and the host told of each removed channel's last."""
        while self._answering or self._reports:
            await asyncio.gather(*self._answering, *self._reports, return_exceptions=True)

    async def forget(self, platform: str, remove: Callable[[bool], Awaitable[T]]) -> T:
        """The owner removes `platform`: `remove(draining)` does it at the service, `draining` saying a reply is streaming there that the service
        should keep its client for. From the call on, the channel's messages, follow-ups and task notices are refused; a removal that fails
        leaves it as it was."""
        self._removed.add(platform)
        draining = platform in self._answering.values()
        try:
            removed = await remove(draining)
        except BaseException:
            self._removed.discard(platform)
            raise
        if draining and platform not in self._answering.values():
            await self._report_drained(platform)                         # the last reply ended while the removal was on its way
        return removed

    def restored(self, platform: str) -> None:
        """The owner enrolled `platform` again: it is obeyed as any enrolled channel."""
        self._removed.discard(platform)

    def _owners(self, event: Inbound | Answer) -> bool:
        """The console's own check: the binding the host reports, `authority` again, and the event not taken before."""
        if event.chat.platform in self._removed:
            self.drops["removed"] += 1
            return False
        enrolled = self._enrolled.get(event.chat.platform)
        if enrolled is None:
            self.drops["unbound"] += 1
            return False
        verdict = authority(enrolled.binding, event.sender, event.chat)
        if verdict.drop is not None:
            self.drops[verdict.drop.value] += 1
            return False
        key = event_key(event)
        if key in self._seen:
            self.drops["duplicate"] += 1
            return False
        self._seen[key] = None
        while len(self._seen) > SEEN:
            self._seen.popitem(last=False)
        return True

    async def _inbound(self, event: Inbound) -> None:
        if not self._owners(event):
            return
        enrolled = self._enrolled[event.chat.platform]
        channel = self._channel_for(enrolled)
        chat, key = await self._where(channel, event)
        if event.command == "new":
            await self._open(chat, key, event)
            await deliver(channel, chat, NEW, self._clock)
            return
        filed = await self._threads.session_of(key)
        if filed is None or not await self._door.exists(filed.session_id):
            filed = await self._open(chat, key, event)
        session = filed.session_id
        if event.command == "stop":
            stopped = await self._door.stop(session)
            await deliver(channel, chat, STOPPING if stopped else NOTHING_RUNNING, self._clock)
            return
        if event.command == "status":
            await deliver(channel, chat, f"Connected as {enrolled.identity.bot_name if enrolled.identity else 'the bot'}; this chat is "
                          f"conversation {session}.", self._clock)
            return
        if note := left_out(event):
            await deliver(channel, chat, note, self._clock)
        if not event.text.strip():
            return
        said = await self._door.say(session, event.text, client_msg_id=_client_msg_id(event), via=event.chat.platform, space=filed.space)
        if said is None:
            await deliver(channel, chat, NOT_DELIVERED, self._clock)
        else:
            self._answering_in(session, channel, chat, filed, None if said.steered else said.trace_id)

    def _answering_in(self, session: str, channel: Channel, chat: ChatRef, filed: Filed, trace: str | None) -> None:
        """Note the chat a conversation is answered in (`_follow_up_here`), and stream run `trace`'s answer into it when the words started one."""
        self._loop = asyncio.get_running_loop()
        self._serving[session] = (channel, chat, filed)
        self._serving.move_to_end(session)
        while len(self._serving) > SEEN:
            self._serving.popitem(last=False)
        if trace is not None:
            self._relay(channel, chat, filed, trace)

    def _relay(self, channel: Channel, chat: ChatRef, filed: Filed, trace: str) -> None:
        """Render run `trace`'s frames into `chat`, for as long as the run answers in the conversation and space the chat is filed under."""
        task: asyncio.Task[object] = asyncio.get_running_loop().create_task(
            render(self._door.frames(trace), channel, chat, self._clock, held=lambda: self._threads.still_filed(filed, trace)))
        self._answering[task] = chat.platform
        task.add_done_callback(self._replied)

    def _replied(self, task: asyncio.Task[object]) -> None:
        """A reply ended. The last one to a removed channel tells the host its client may close."""
        platform = self._answering.pop(task, "")
        if platform in self._removed and platform not in self._answering.values():
            report: asyncio.Task[object] = asyncio.get_running_loop().create_task(self._report_drained(platform))
            self._reports.add(report)
            report.add_done_callback(self._reports.discard)

    async def _report_drained(self, platform: str) -> None:
        try:
            await self._host.drained(platform)
        except Exception as exc:                                         # noqa: BLE001 - the host closes the client at its own deadline
            log.warning("channels: the host was not told %s has finished its replies (%s); it closes the client by itself", platform, type(exc).__name__)

    def _follow_up_here(self, session_id: str) -> tuple[str | None, Callable[[str], None]] | None:
        """For a follow-up the console starts in `session_id` (`Door.follow_ups`): the space its chat is filed in and the relay that streams the answer
        into that chat, scheduled on this pump's loop from whichever thread starts it. None for a conversation this pump has not answered in."""
        served, loop = self._serving.get(session_id), self._loop
        if served is None or loop is None:
            return None
        channel, chat, filed = served
        if chat.platform in self._removed:
            return None

        def start(trace: str) -> None:
            if chat.platform not in self._removed:                       # removed after the follow-up was asked for: no notice is sent
                self._relay(channel, chat, filed, trace)

        def relay(trace: str) -> None:
            loop.call_soon_threadsafe(start, trace)

        return filed.space, relay

    async def _where(self, channel: Channel, event: Inbound) -> tuple[ChatRef, str]:
        """The chat the answer goes to and its session key: a top-level channel message opens a thread on itself where the platform has
        threads (one session per channel where it has none, or the thread could not be opened)."""
        key = session_key(event.chat)
        if not key.opens_thread or not channel.limits.threads:
            return event.chat, key.key
        opened = await self._host.do(ThreadOp(MessageRef(event.chat, event.event_id), _title(event)))
        if opened.ok and opened.chat is not None:
            return opened.chat, session_key(opened.chat).key
        return event.chat, key.key

    async def _open(self, chat: ChatRef, key: str, event: Inbound) -> Filed:
        session = await self._door.open_session(chat.platform, _title(event))
        return await self._threads.file(key, chat.platform, session)


def _title(event: Inbound) -> str:
    if event.command:
        return "New conversation"
    first = event.text.strip().splitlines()[0] if event.text.strip() else ""
    return first[:TITLE_CHARS] or "New conversation"


def _client_msg_id(event: Inbound) -> str:
    """The door's id for this message: its chat-scoped key, hashed to the door's 64 characters, so a redelivery is one message."""
    return sha256_hex(event_key(event))[:32]
