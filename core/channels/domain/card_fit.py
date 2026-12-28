"""What a card looks like in a chat. Approve is offered only when the whole action is on the message; otherwise the message names the
card, offers Deny, and links to it in the browser. Deny is always offered where buttons exist. Every adapter renders `shown`, and the
approvals path applies it before it asks.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.channels.domain.outbound import Choice, ChoiceStyle, Prompt
from core.channels.domain.platform import Limits

__all__ = ["TOO_LONG", "Shown", "shown"]

TOO_LONG = "The action is too long to show here in full. Open the card to read it and approve there:"


@dataclass(frozen=True)
class Shown:
    text: str
    choices: tuple[Choice, ...]
    whole: bool


def shown(card: Prompt, limits: Limits) -> Shown:
    full = f"{card.title}\n\n{card.action}\n\n{card.link}"
    whole = len(full) <= limits.max_chars
    text = full if whole else f"{card.title}\n\n{TOO_LONG}\n{card.link}"[: limits.max_chars]
    if not limits.buttons:
        return Shown(text, (), whole)
    keep = tuple(c for c in card.choices if whole or c.style is ChoiceStyle.DENY)
    return Shown(text, keep, whole)
