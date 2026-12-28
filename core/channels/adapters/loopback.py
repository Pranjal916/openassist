"""The loopback channel: an adapter over `LoopbackPlatform`, in memory. It is the test double for the pump, the renderer and the approval
path, and it passes `tests/channels/contract.py` like every platform's adapter must.

Mapping only, as every adapter: a platform message or press becomes an `Inbound` or an `Answer` with the platform's ids, handed to the
sink whoever sent it. Whose words they are is decided past the sink (`app/intake.py`), never here.
"""

from __future__ import annotations

from core.channels.adapters.loopback_platform import BOT, Closed, LoopbackPlatform, Posted, Press
from core.channels.domain.card_fit import Shown
from core.channels.domain.commands import command_of
from core.channels.domain.inbound import Answer, AttachmentMeta, Inbound, Outside, Sender, Status, StatusKind
from core.channels.domain.outbound import Body, Sent
from core.channels.domain.platform import Identity, Limits, Secret
from core.channels.domain.refs import ChatRef, MessageRef
from core.channels.ports import Sink

__all__ = ["LIMITS", "Loopback", "answer_of", "inbound_of"]

LIMITS = Limits(max_chars=2000, min_edit_s=1.0)


def inbound_of(msg: Posted) -> Inbound:
    """Only the typed words are the text; a quote is counted as outside, a file is named and not read."""
    outside = Outside(1, ("quote",)) if msg.quote else Outside()
    files = tuple(AttachmentMeta(name, size, kind) for name, size, kind in msg.files)
    sender = Sender(msg.author.id, msg.author.name, is_bot=msg.author.bot, is_webhook=msg.author.webhook)
    return Inbound(msg.id, sender, msg.chat, msg.typed, sent_ms=int(msg.sent_s * 1000), outside=outside, attachments=files,
                   command=command_of(msg.typed))


def answer_of(press: Press) -> Answer:
    sender = Sender(press.by.id, press.by.name, is_bot=press.by.bot, is_webhook=press.by.webhook)
    return Answer(press.choice.nonce, sender, press.message.ref)


class Loopback:
    platform = LoopbackPlatform.name
    limits = LIMITS

    def __init__(self, world: LoopbackPlatform) -> None:
        self._world = world
        self._sink: Sink | None = None

    async def connect(self, secret: Secret, sink: Sink, *, is_reconnect: bool = False, owner_id: str = "") -> Identity:
        if not secret.reveal():
            raise ValueError("loopback: an empty secret does not connect")
        self._world.detach(self._receive)
        self._sink = sink
        self._world.attach(self._receive, resume=is_reconnect)
        sink(Status(self.platform, StatusKind.RESUMED if is_reconnect else StatusKind.CONNECTED))
        return Identity(BOT.id, "loopback-app", BOT.name, owner_dm=self._world.dms.get(owner_id, "") if owner_id else "")

    async def disconnect(self) -> None:
        self._world.detach(self._receive)
        if self._sink is not None:
            self._sink(Status(self.platform, StatusKind.DISCONNECTED))
        self._sink = None

    async def send(self, to: ChatRef, body: Body) -> Sent:
        return self._world.bot_send(to, body.text, body.file)

    async def edit(self, msg: MessageRef, text: str, *, final: bool) -> Sent:
        return self._world.bot_edit(msg, text)

    async def typing(self, to: ChatRef) -> Sent:
        return Sent(True)

    async def open_thread(self, at: MessageRef, title: str) -> Sent:
        return self._world.bot_thread(at)

    async def prompt(self, to: ChatRef, view: Shown) -> Sent:
        return self._world.bot_send(to, view.text, None, view.choices)

    async def retire(self, msg: MessageRef, outcome: str) -> Sent:
        return self._world.bot_retire(msg, outcome)

    def _receive(self, item: Posted | Press | Closed) -> None:
        if self._sink is None:
            return
        if isinstance(item, Closed):
            self._sink(Status(self.platform, StatusKind.CLOSED, item.reason))
            return
        self._sink(answer_of(item) if isinstance(item, Press) else inbound_of(item))
