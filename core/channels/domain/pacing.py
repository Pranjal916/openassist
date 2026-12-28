"""Streaming an answer by editing one message: when an edit may go, what a result does to the pace, and what is left to send at the end.

An edit goes at most once per `min_edit_s`, never before a rate limit's `retry_after`, and only while the text fits one message. Three
rate-limited edits stop editing for good; the end then sends what the message does not yet show as new messages (`tail`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from core.channels.domain.outbound import ErrorKind, Sent
from core.channels.domain.platform import Limits

__all__ = ["STRIKES_TO_STOP", "Pace", "due", "edited", "tail"]

STRIKES_TO_STOP = 3


@dataclass(frozen=True)
class Pace:
    """`shown` is the text the message holds now; `last_s` when it last changed (the placeholder's send counts)."""

    shown: str = ""
    last_s: float | None = None
    not_before_s: float = 0.0
    strikes: int = 0

    @property
    def stopped(self) -> bool:
        return self.strikes >= STRIKES_TO_STOP


def due(pace: Pace, text: str, now: float, limits: Limits) -> bool:
    """Whether an edit to `text` may go at `now`."""
    if pace.stopped or not limits.edits or text == pace.shown or len(text) > limits.max_chars:
        return False
    return now >= pace.not_before_s and (pace.last_s is None or now - pace.last_s >= limits.min_edit_s)


def edited(pace: Pace, text: str, now: float, sent: Sent, limits: Limits) -> Pace:
    """The pace after an edit to `text` came back `sent`."""
    if sent.ok:
        return replace(pace, shown=text, last_s=now)
    if sent.error_kind is ErrorKind.RATE_LIMITED:
        wait = sent.retry_after_s if sent.retry_after_s is not None else limits.min_edit_s
        return replace(pace, last_s=now, not_before_s=now + wait, strikes=pace.strikes + 1)
    return replace(pace, last_s=now)


def tail(pace: Pace, final: str) -> str | None:
    """What follows the shown text to make `final`, or None when the message shows something `final` does not start with."""
    return final[len(pace.shown):] if final.startswith(pace.shown) else None
