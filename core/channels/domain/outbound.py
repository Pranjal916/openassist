"""What goes out to a platform and what comes back: a body, a card with its choices, and the result of a send."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.channels.domain.refs import ChatRef, MessageRef

__all__ = ["Body", "Choice", "ChoiceStyle", "ErrorKind", "OutFile", "Prompt", "Sent"]


@dataclass(frozen=True)
class OutFile:
    name: str
    data: bytes


@dataclass(frozen=True)
class Body:
    text: str
    file: OutFile | None = None
    reply_to: MessageRef | None = None


class ErrorKind(StrEnum):
    TOO_LONG = "too_long"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    TRANSIENT = "transient"
    #: The platform has no such thing (`Limits`): the app degrades, as it would not for a missing permission.
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class Sent:
    """`message` is what was sent or edited; `chat` a thread that was opened. A failure names its kind, and a rate limit its wait."""

    ok: bool
    message: MessageRef | None = None
    error_kind: ErrorKind | None = None
    retry_after_s: float | None = None
    chat: ChatRef | None = None


class ChoiceStyle(StrEnum):
    APPROVE = "approve"
    DENY = "deny"


@dataclass(frozen=True)
class Choice:
    """One button. `nonce` names one request and nothing else; the console spends it once."""

    nonce: str
    label: str
    style: ChoiceStyle


@dataclass(frozen=True)
class Prompt:
    """A card as a chat shows it: the browser card's exact action text, its choices, and a link to it there."""

    title: str
    action: str
    choices: tuple[Choice, ...]
    link: str
