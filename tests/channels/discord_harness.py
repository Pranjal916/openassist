"""The contract suite's harness for the Discord adapter, over a fake Discord: no network, no SDK, no token."""

from __future__ import annotations

import itertools
from collections import deque
from dataclasses import dataclass, field

from core.channels.adapters.discord import CUSTOM_ID, INTENTS, Button, DiscordChannel, Listener, Me, Note, Refused, Tap
from core.channels.app.host import LocalHost
from core.channels.app.intake import Intake
from core.channels.domain.authority import Binding
from core.channels.domain.inbound import AttachmentMeta, StatusKind
from core.channels.domain.outbound import ErrorKind, OutFile
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from tests.channels.clock import FakeClock
from tests.channels.contract import View

PLATFORM = "discord"
#: How many recent messages a gateway resume replays.
_RESUME = 16


@dataclass(frozen=True)
class User:
    id: str
    name: str
    bot: bool = False
    webhook: bool = False


BOT = User("9000", "OpenAssist", bot=True)
OWNER = User("1001", "Robin")
GUILD, ROOM_ID, DM_ID = "3001", "4001", "2001"


@dataclass
class Posted:
    id: str
    chat: ChatRef
    author: User
    text: str
    replied: bool = False
    files: tuple[tuple[str, int, str], ...] = ()
    file: OutFile | None = None
    buttons: tuple[Button, ...] = ()
    outcome: str = ""
    sent_s: float = 0.0
    edits_s: list[float] = field(default_factory=list)


class FakeDiscord:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.messages: dict[tuple[str, str], Posted] = {}       # (channel id, message id) -> message
        self.chats: dict[str, ChatRef] = {}                     # channel id -> the place it is
        self.clients: list[FakeTransport] = []
        self.recent: deque[Note] = deque(maxlen=_RESUME)
        self._ids = itertools.count(700000)
        self._throttle: deque[float] = deque()
        self.tokens_seen: list[str] = []

    def close_for_good(self, reason: str) -> None:
        """Discord ends every client for good (the token was reset): each is told, through the transport's listener, and is gone."""
        clients, self.clients = self.clients, []
        for client in clients:
            client.listener.status(StatusKind.CLOSED, reason)

    def post(self, who: User, chat: ChatRef, text: str, *, quote: str = "", files: tuple[tuple[str, int, str], ...] = (),
             message_id: str = "") -> Posted:
        channel = chat.thread_id or chat.chat_id
        self.chats.setdefault(channel, chat)
        posted = Posted(message_id or str(next(self._ids)), chat, who, text, replied=bool(quote), files=files, sent_s=self.clock.now())
        self.messages[(channel, posted.id)] = posted
        note = self._note(posted)
        self.recent.append(note)
        for client in list(self.clients):
            client.listener.message(note)
        return posted

    def redeliver(self, message_id: str) -> None:
        for note in [n for n in self.recent if n.message_id == message_id]:
            for client in list(self.clients):
                client.listener.message(note)

    def press(self, msg: MessageRef, style: str, who: User) -> bool:
        posted = self.messages[(msg.chat.thread_id or msg.chat.chat_id, msg.message_id)]
        button = next((b for b in posted.buttons if b.style.value == style), None)
        if button is None:
            return False
        chat = posted.chat
        tap = Tap(button.custom_id, who.id, chat.thread_id or chat.chat_id, posted.id, who.name, who.bot, chat.scope_id,
                  chat.chat_id if chat.thread_id else "", bool(chat.thread_id))
        for client in list(self.clients):
            client.listener.tap(tap)
        return True

    def throttle(self, retry_after_s: float) -> None:
        self._throttle.append(retry_after_s)

    def in_chat(self, chat: ChatRef) -> list[Posted]:
        return [m for m in self.messages.values() if m.chat == chat]

    def _gate(self) -> None:
        if self._throttle:
            raise Refused(ErrorKind.RATE_LIMITED, self._throttle.popleft())

    def _find(self, channel_id: str, message_id: str) -> Posted:
        try:
            return self.messages[(channel_id, message_id)]
        except KeyError:
            raise Refused(ErrorKind.NOT_FOUND) from None

    def bot_send(self, channel_id: str, text: str, file: OutFile | None, buttons: tuple[Button, ...]) -> str:
        self._gate()
        chat = self.chats.get(channel_id)
        if chat is None:
            raise Refused(ErrorKind.NOT_FOUND)
        if not text and file is None:
            raise Refused(ErrorKind.FORBIDDEN)                    # Discord refuses an empty message
        posted = Posted(str(next(self._ids)), chat, BOT, text, file=file, buttons=buttons, sent_s=self.clock.now())
        self.messages[(channel_id, posted.id)] = posted
        return posted.id

    def bot_edit(self, channel_id: str, message_id: str, text: str) -> None:
        self._gate()
        posted = self._find(channel_id, message_id)
        posted.text = text
        posted.edits_s.append(self.clock.now())

    def bot_retire(self, channel_id: str, message_id: str, outcome: str) -> None:
        self._gate()
        posted = self._find(channel_id, message_id)
        posted.buttons, posted.outcome = (), outcome

    def bot_thread(self, channel_id: str, message_id: str, name: str) -> str:
        self._gate()
        at = self._find(channel_id, message_id)
        assert at.chat.kind is ChatKind.CHANNEL and 0 < len(name) <= 100
        thread = message_id                      # Discord gives a thread opened on a message the message's id; the transport answers it again
        self.chats[thread] = ChatRef(PLATFORM, ChatKind.THREAD, at.chat.chat_id, at.chat.scope_id, thread)
        return thread

    @staticmethod
    def _note(p: Posted) -> Note:
        chat = p.chat
        files = tuple(AttachmentMeta(n, s, t) for n, s, t in p.files)
        return Note(p.id, p.author.id, chat.thread_id or chat.chat_id, p.text, author_name=p.author.name, author_bot=p.author.bot,
                    webhook=p.author.webhook, guild_id=chat.scope_id, parent_id=chat.chat_id if chat.thread_id else "",
                    is_thread=bool(chat.thread_id), replied=p.replied, attachments=files, created_ms=int(p.sent_s * 1000))


class FakeTransport:
    """One client of the fake Discord: started once, closed once."""

    def __init__(self, world: FakeDiscord) -> None:
        self.world = world
        self.listener: Listener
        self.closed = False

    async def start(self, token: str, listener: Listener, *, resume: bool = False, owner_id: str = "") -> Me:
        if not token:
            raise Refused(ErrorKind.FORBIDDEN)
        self.world.tokens_seen.append(token)
        self.listener = listener
        self.world.clients.append(self)
        if resume:
            for note in list(self.world.recent):
                listener.message(note)
        return Me(BOT.id, "8000", BOT.name, (GUILD,), INTENTS, DM_ID if owner_id == OWNER.id else "")

    async def close(self) -> None:
        if not self.closed and self in self.world.clients:
            self.world.clients.remove(self)
        self.closed = True

    async def send(self, channel_id: str, text: str, *, file: OutFile | None = None, reply_to: str | None = None,
                   buttons: tuple[Button, ...] = ()) -> str:
        assert all(b.custom_id.startswith(CUSTOM_ID) for b in buttons)
        return self.world.bot_send(channel_id, text, file, buttons)

    async def edit(self, channel_id: str, message_id: str, text: str) -> None:
        self.world.bot_edit(channel_id, message_id, text)

    async def retire(self, channel_id: str, message_id: str, outcome: str) -> None:
        self.world.bot_retire(channel_id, message_id, outcome)

    async def typing(self, channel_id: str) -> None:
        self.world._gate()

    async def thread(self, channel_id: str, message_id: str, name: str) -> str:
        return self.world.bot_thread(channel_id, message_id, name)


def chat(kind: ChatKind, chat_id: str, scope: str = "") -> ChatRef:
    return ChatRef(PLATFORM, kind, chat_id, scope)


class DiscordHarness:
    owner_id = OWNER.id

    def __init__(self) -> None:
        self.clock = FakeClock()
        self.world = FakeDiscord(self.clock)
        self.channel = DiscordChannel(lambda: FakeTransport(self.world))
        self.dm = chat(ChatKind.DM, DM_ID)
        self.room = chat(ChatKind.CHANNEL, ROOM_ID, GUILD)
        self.binding = Binding(PLATFORM, OWNER.id, GUILD, frozenset({ROOM_ID}))
        self.world.chats.update({DM_ID: self.dm, ROOM_ID: self.room})      # the owner's DM with the bot and the channel exist already
        self.restart()

    def restart(self) -> None:
        self.intake = Intake()
        self.host = LocalHost({PLATFORM: self.channel}, self.intake)

    def owner_says(self, text: str, where: ChatRef | None = None, *, quote: str = "",
                   files: tuple[tuple[str, int, str], ...] = (), message_id: str = "") -> str:
        return self.world.post(OWNER, where or self.dm, text, quote=quote, files=files, message_id=message_id).id

    def stranger_says(self, how: str, text: str) -> None:
        who, where = {
            "stranger": (User("1002", "Eve"), chat(ChatKind.DM, "2002")),
            "name_alike": (User("1003", OWNER.name), chat(ChatKind.DM, "2003")),
            "bot": (User(OWNER.id, OWNER.name, bot=True), self.room),
            "webhook": (User(OWNER.id, OWNER.name, webhook=True), self.room),
            "other_scope": (OWNER, chat(ChatKind.CHANNEL, "4002", "3002")),
            "other_channel": (OWNER, chat(ChatKind.CHANNEL, "4009", GUILD)),
            "group_dm": (OWNER, chat(ChatKind.DM, "2009")),
        }[how]
        self.world.post(who, where, text)

    def redeliver(self, event_id: str) -> None:
        self.world.redeliver(event_id)

    def press(self, msg: MessageRef, style: str, *, owner: bool = True) -> bool:
        return self.world.press(msg, style, OWNER if owner else User("1002", "Eve"))

    def throttle(self, retry_after_s: float) -> None:
        self.world.throttle(retry_after_s)

    def _posted(self, msg: MessageRef) -> Posted:
        return self.world.messages[(msg.chat.thread_id or msg.chat.chat_id, msg.message_id)]

    def view(self, msg: MessageRef) -> View:
        posted = self._posted(msg)
        file = (posted.file.name, posted.file.data) if posted.file else None
        return View(posted.text, tuple(b.style.value for b in posted.buttons), posted.outcome, file)

    def bot_messages(self, chat: ChatRef) -> list[View]:
        return [self.view(MessageRef(m.chat, m.id)) for m in self.world.in_chat(chat) if m.author == BOT]

    def shown_at(self, msg: MessageRef) -> list[float]:
        posted = self._posted(msg)
        return [posted.sent_s, *posted.edits_s]

    def live_clients(self) -> int:
        return len(self.world.clients)

    def close_for_good(self, reason: str) -> None:
        self.world.close_for_good(reason)
