"""What an adapter hands its sink: a message, a button press, or a change in the connection. Mapped from the platform's own objects and
never trusted by that: `authority.authority` decides whose words they are, outside every adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from core.channels.domain.refs import ChatRef, MessageRef

__all__ = ["Answer", "AttachmentMeta", "Cursor", "Event", "Events", "Inbound", "Numbered", "Outside", "Sender", "Status", "StatusKind",
           "event_key"]


@dataclass(frozen=True)
class Sender:
    """`user_id` is what authority reads. `name` is for display only: a name that copies the owner's is nobody's proof."""

    user_id: str
    name: str = ""
    is_bot: bool = False
    is_webhook: bool = False


@dataclass(frozen=True)
class Outside:
    """Words in the message the owner did not type (a quoted reply, a forward, an embed), counted and named, never carried."""

    count: int = 0
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True)
class AttachmentMeta:
    """A file sent with the message: its name, size and type, never its bytes."""

    name: str
    size: int
    type: str = ""


@dataclass(frozen=True)
class Inbound:
    """One message. `event_id` is the platform's message id, unique within its chat only (Telegram's and Slack's are per chat):
    `event_key` scopes it to the chat for the dedupe and the chat door's `client_msg_id`. `text` is only what the sender typed; `command`
    is `commands.command_of(text)`."""

    event_id: str
    sender: Sender
    chat: ChatRef
    text: str
    sent_ms: int = 0
    outside: Outside = field(default_factory=Outside)
    attachments: tuple[AttachmentMeta, ...] = ()
    command: str | None = None


@dataclass(frozen=True)
class Answer:
    """A press of a card's button. The adapter has already acknowledged it to the platform. `nonce` is the button's: what the press
    means (Approve or Deny) is what the console stored against that nonce, never a word the adapter supplies."""

    nonce: str
    sender: Sender
    message: MessageRef

    @property
    def chat(self) -> ChatRef:
        return self.message.chat


class StatusKind(StrEnum):
    CONNECTED = "connected"
    RESUMED = "resumed"
    DISCONNECTED = "disconnected"
    #: The client ended for good after it was ready (the token was reset, an intent was switched off): nothing reconnects it but a Check.
    #: `detail` says why.
    CLOSED = "closed"


@dataclass(frozen=True)
class Status:
    platform: str
    kind: StatusKind
    detail: str = ""


Event = Inbound | Answer | Status


def event_key(event: Inbound | Answer) -> str:
    """What makes a message or a press itself: its platform, its chat and its id there (a press, the card message it was made on, so
    a second press of any button on one card is the same press)."""
    chat = event.chat
    where = f"{chat.platform}:{chat.scope_id}:{chat.chat_id}:{chat.thread_id}"
    if isinstance(event, Inbound):
        return f"message:{where}:{event.event_id}"
    return f"answer:{where}:{event.message.message_id}"


@dataclass(frozen=True)
class Numbered:
    """An event as the host's ring holds it: `seq` is its place in the host's run (`Cursor`)."""

    seq: int
    event: Event


@dataclass(frozen=True)
class Cursor:
    """Where a reader of `ChannelHost.events` is: the host's run (`epoch`, minted per start) and the last `seq` read in it. A cursor of
    another run reads that run from its start, so a restarted host's first events are never skipped as already read."""

    epoch: str = ""
    seq: int = 0


@dataclass(frozen=True)
class Events:
    """One read of the host's events after a cursor. `gap` says events after the cursor are gone unread (the ring rolled over). `dead` is the
    places of items the reader could not decode (`wire.events_in`): dead letters, read past and counted, never read again."""

    epoch: str
    items: tuple[Numbered, ...] = ()
    gap: bool = False
    dead: tuple[int, ...] = ()

    def cursor(self, before: Cursor) -> Cursor:
        """The cursor to read on from: the last item read or given up as a dead letter, or `before` moved into this run."""
        last = max((*(n.seq for n in self.items), *self.dead), default=None)
        if last is not None:
            return Cursor(self.epoch, last)
        return before if before.epoch == self.epoch else Cursor(self.epoch, 0)
