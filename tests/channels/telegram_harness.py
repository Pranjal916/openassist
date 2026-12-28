"""The contract suite's harness for the Telegram adapter, over a fake Telegram: no network, no SDK, no token. A private chat's id is its
user's; the enrolled room is a group, which is its own server (the row is DMs only, so only this harness's own binding enrols one)."""

from __future__ import annotations

import itertools
from collections import deque
from dataclasses import dataclass, field

from core.channels.adapters.telegram import CUSTOM_ID, Button, Listener, Me, Note, Refused, Tap, TelegramChannel
from core.channels.app.host import LocalHost
from core.channels.app.intake import Intake
from core.channels.domain.authority import Binding
from core.channels.domain.inbound import AttachmentMeta, StatusKind
from core.channels.domain.outbound import ErrorKind, OutFile
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from tests.channels.clock import FakeClock
from tests.channels.contract import View

PLATFORM = "telegram"
_RESUME = 16


@dataclass(frozen=True)
class User:
    id: str
    name: str
    bot: bool = False
    on_behalf: bool = False


BOT = User("7000", "OpenAssist", bot=True)
OWNER = User("1001", "Robin")
GROUP = "-1004001"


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


class FakeTelegram:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.messages: dict[tuple[str, str], Posted] = {}
        self.chats: dict[str, ChatRef] = {}
        self.clients: list[FakeTransport] = []
        self.recent: deque[Note] = deque(maxlen=_RESUME)
        self._ids = itertools.count(500)
        self._throttle: deque[float] = deque()
        self.tokens_seen: list[str] = []

    def close_for_good(self, reason: str) -> None:
        clients, self.clients = self.clients, []
        for client in clients:
            client.listener.status(StatusKind.CLOSED, reason)

    def post(self, who: User, chat: ChatRef, text: str, *, quote: str = "", files: tuple[tuple[str, int, str], ...] = (),
             message_id: str = "", media_group_id: str = "") -> Posted:
        self.chats.setdefault(chat.chat_id, chat)
        posted = Posted(message_id or str(next(self._ids)), chat, who, text, replied=bool(quote), files=files, sent_s=self.clock.now())
        self.messages[(chat.chat_id, posted.id)] = posted
        note = Note(posted.id, chat.chat_id, who.id, text, private=chat.kind is ChatKind.DM, author_name=who.name, author_bot=who.bot,
                    on_behalf=who.on_behalf, replied=posted.replied, attachments=tuple(AttachmentMeta(n, s, t) for n, s, t in files),
                    created_ms=int(posted.sent_s * 1000), media_group_id=media_group_id)
        self.recent.append(note)
        for client in list(self.clients):
            client.listener.message(note)
        return posted

    def redeliver(self, message_id: str) -> None:
        for note in [n for n in self.recent if n.message_id == message_id]:
            for client in list(self.clients):
                client.listener.message(note)

    def press(self, msg: MessageRef, style: str, who: User) -> bool:
        posted = self.messages[(msg.chat.chat_id, msg.message_id)]
        button = next((b for b in posted.buttons if b.style.value == style), None)
        if button is None:
            return False
        tap = Tap(button.data, who.id, posted.chat.chat_id, posted.id, private=posted.chat.kind is ChatKind.DM, user_name=who.name,
                  user_bot=who.bot)
        for client in list(self.clients):
            client.listener.tap(tap)
        return True

    def gate(self) -> None:
        if self._throttle:
            raise Refused(ErrorKind.RATE_LIMITED, self._throttle.popleft())

    def find(self, chat_id: str, message_id: str) -> Posted:
        try:
            return self.messages[(chat_id, message_id)]
        except KeyError:
            raise Refused(ErrorKind.NOT_FOUND) from None

    def bot_send(self, chat_id: str, text: str, file: OutFile | None, buttons: tuple[Button, ...]) -> str:
        self.gate()
        chat = self.chats.get(chat_id)
        if chat is None:
            raise Refused(ErrorKind.NOT_FOUND)
        if not text and file is None:
            raise Refused(ErrorKind.FORBIDDEN)
        posted = Posted(str(next(self._ids)), chat, BOT, text, file=file, buttons=buttons, sent_s=self.clock.now())
        self.messages[(chat_id, posted.id)] = posted
        return posted.id


class FakeTransport:
    def __init__(self, world: FakeTelegram) -> None:
        self.world = world
        self.listener: Listener
        self.closed = False

    async def start(self, token: str, listener: Listener, *, resume: bool = False) -> Me:
        if not token:
            raise Refused(ErrorKind.FORBIDDEN)
        self.world.tokens_seen.append(token)
        self.listener = listener
        self.world.clients.append(self)
        if resume:                                   # an update not yet confirmed is polled again
            for note in list(self.world.recent):
                listener.message(note)
        return Me(BOT.id, "openassist_bot", BOT.name)

    async def close(self) -> None:
        if not self.closed and self in self.world.clients:
            self.world.clients.remove(self)
        self.closed = True

    async def send(self, chat_id: str, text: str, *, file: OutFile | None = None, reply_to: str | None = None,
                   buttons: tuple[Button, ...] = ()) -> str:
        assert all(b.data.startswith(CUSTOM_ID) and len(b.data.encode()) <= 64 for b in buttons)
        return self.world.bot_send(chat_id, text, file, buttons)

    async def edit(self, chat_id: str, message_id: str, text: str) -> None:
        self.world.gate()
        posted = self.world.find(chat_id, message_id)
        posted.text = text
        posted.edits_s.append(self.world.clock.now())

    async def retire(self, chat_id: str, message_id: str, outcome: str) -> None:
        self.world.gate()
        posted = self.world.find(chat_id, message_id)
        posted.buttons, posted.outcome = (), outcome

    async def typing(self, chat_id: str) -> None:
        self.world.gate()


class TelegramHarness:
    owner_id = OWNER.id
    #: Ways in the suite that Telegram has no shape for: a group is its own server, and it has no group DM apart from a group.
    unplaced = frozenset({"other_channel", "group_dm"})

    def __init__(self, clock: FakeClock | None = None) -> None:
        self.clock = clock or FakeClock()
        self.world = FakeTelegram(self.clock)
        self.channel = TelegramChannel(lambda: FakeTransport(self.world), self.clock)
        self.dm = ChatRef(PLATFORM, ChatKind.DM, OWNER.id)
        self.room = ChatRef(PLATFORM, ChatKind.CHANNEL, GROUP, GROUP)
        self.binding = Binding(PLATFORM, OWNER.id, GROUP, frozenset({GROUP}))
        self.world.chats.update({OWNER.id: self.dm, GROUP: self.room})
        self.restart()

    def restart(self) -> None:
        self.intake = Intake()
        self.host = LocalHost({PLATFORM: self.channel}, self.intake)

    def owner_says(self, text: str, where: ChatRef | None = None, *, quote: str = "",
                   files: tuple[tuple[str, int, str], ...] = (), message_id: str = "", media_group_id: str = "") -> str:
        return self.world.post(OWNER, where or self.dm, text, quote=quote, files=files, message_id=message_id,
                               media_group_id=media_group_id).id

    def stranger_says(self, how: str, text: str) -> None:
        who, where = {
            "stranger": (User("1002", "Eve"), ChatRef(PLATFORM, ChatKind.DM, "1002")),
            "name_alike": (User("1003", OWNER.name), ChatRef(PLATFORM, ChatKind.DM, "1003")),
            "bot": (User(OWNER.id, OWNER.name, bot=True), self.room),
            "webhook": (User(OWNER.id, OWNER.name, on_behalf=True), self.room),
            "other_scope": (OWNER, ChatRef(PLATFORM, ChatKind.CHANNEL, "-1004002", "-1004002")),
        }[how]
        self.world.post(who, where, text)

    def redeliver(self, event_id: str) -> None:
        self.world.redeliver(event_id)

    def press(self, msg: MessageRef, style: str, *, owner: bool = True) -> bool:
        return self.world.press(msg, style, OWNER if owner else User("1002", "Eve"))

    def throttle(self, retry_after_s: float) -> None:
        self.world._throttle.append(retry_after_s)

    def view(self, msg: MessageRef) -> View:
        posted = self.world.messages[(msg.chat.chat_id, msg.message_id)]
        file = (posted.file.name, posted.file.data) if posted.file else None
        return View(posted.text, tuple(b.style.value for b in posted.buttons), posted.outcome, file)

    def bot_messages(self, chat: ChatRef) -> list[View]:
        return [self.view(MessageRef(m.chat, m.id)) for m in self.world.messages.values() if m.chat == chat and m.author == BOT]

    def shown_at(self, msg: MessageRef) -> list[float]:
        posted = self.world.messages[(msg.chat.chat_id, msg.message_id)]
        return [posted.sent_s, *posted.edits_s]

    def live_clients(self) -> int:
        return len(self.world.clients)

    def close_for_good(self, reason: str) -> None:
        self.world.close_for_good(reason)
