"""The contract suite's harness for the loopback adapter: people act on the in-memory platform, the suite reads what it shows."""

from __future__ import annotations

from core.channels.adapters.loopback import Loopback
from core.channels.adapters.loopback_platform import BOT, LoopbackPlatform, User
from core.channels.app.host import LocalHost
from core.channels.app.intake import Intake
from core.channels.domain.authority import Binding
from core.channels.domain.refs import ChatKind, ChatRef, MessageRef
from tests.channels.clock import FakeClock
from tests.channels.contract import View

PLATFORM = LoopbackPlatform.name
OWNER = User("u-owner", "Robin")
STRANGER = User("u-eve", "Eve")


def chat(kind: ChatKind, chat_id: str, scope: str = "") -> ChatRef:
    return ChatRef(PLATFORM, kind, chat_id, scope)


class LoopbackHarness:
    owner_id = OWNER.id

    def __init__(self) -> None:
        self.clock = FakeClock()
        self.world = LoopbackPlatform(self.clock)
        self.world.dms[OWNER.id] = "dm-owner"           # the platform names the owner's DM at connect, as Discord does
        self.channel = Loopback(self.world)
        self.dm = chat(ChatKind.DM, "dm-owner")
        self.room = chat(ChatKind.CHANNEL, "c-1", "g-1")
        self.binding = Binding(PLATFORM, OWNER.id, "g-1", frozenset({"c-1"}))
        self.restart()

    def restart(self) -> None:
        self.intake = Intake()
        self.host = LocalHost({PLATFORM: self.channel}, self.intake)

    def owner_says(self, text: str, where: ChatRef | None = None, *, quote: str = "",
                   files: tuple[tuple[str, int, str], ...] = (), message_id: str = "") -> str:
        return self.world.post(OWNER, where or self.dm, text, quote=quote, files=files, message_id=message_id).id

    def stranger_says(self, how: str, text: str) -> None:
        who, where = {
            "stranger": (STRANGER, chat(ChatKind.DM, "dm-eve")),
            "name_alike": (User("u-mallory", OWNER.name), chat(ChatKind.DM, "dm-mallory")),
            "bot": (User(OWNER.id, OWNER.name, bot=True), self.room),
            "webhook": (User(OWNER.id, OWNER.name, webhook=True), self.room),
            "other_scope": (OWNER, chat(ChatKind.CHANNEL, "c-1", "g-2")),
            "other_channel": (OWNER, chat(ChatKind.CHANNEL, "c-9", "g-1")),
            "group_dm": (OWNER, chat(ChatKind.DM, "gdm-1")),
        }[how]
        self.world.post(who, where, text)

    def redeliver(self, event_id: str) -> None:
        self.world.redeliver(event_id)

    def press(self, msg: MessageRef, style: str, *, owner: bool = True) -> bool:
        return self.world.press(msg.message_id, style, OWNER if owner else STRANGER)

    def throttle(self, retry_after_s: float) -> None:
        self.world.throttle(retry_after_s)

    def view(self, msg: MessageRef) -> View:
        posted = self.world.messages[msg.message_id]
        file = (posted.file.name, posted.file.data) if posted.file else None
        return View(posted.typed, tuple(c.style.value for c in posted.buttons), posted.outcome, file)

    def bot_messages(self, chat: ChatRef) -> list[View]:
        return [self.view(m.ref) for m in self.world.in_chat(chat) if m.author == BOT]

    def shown_at(self, msg: MessageRef) -> list[float]:
        posted = self.world.messages[msg.message_id]
        return [posted.sent_s, *posted.edits_s]

    def live_clients(self) -> int:
        return len(self.world.clients)

    def close_for_good(self, reason: str) -> None:
        self.world.close_for_good(reason)
