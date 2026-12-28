"""A checkpoint that will not end. The summary call's own stream is watched, and stopped when the words pass the cap (`numbers.summary_cap`) or the tail repeats.

A 7B model asked for 2,000 tokens wrote 5,048 of one list in 274 seconds (the owner's requests, `echo checking 37`, `echo checking 38`, and on), and the pass was only over when the
provider's own limit stopped it. Waiting for a limit is waiting for the slowest outcome, and a looping list is no checkpoint, so the stream is stopped the moment it is one.

THE CAP COUNTS THE ANSWER CHANNEL. A model whose server sends its thinking on the thinking channel is not charged for it (the wire's own limit carries its allowance). A model that writes its scratchpad
into the content, as `<think>` tags, is: the scratchpad and the checkpoint together may not pass the cap, and a pass that does is thrown away and replaced by rung 1.
"""

from __future__ import annotations

import re

from core.compaction.domain import numbers
from core.config.compaction import CHARS_PER_TOKEN

__all__ = ["Runaway", "repeats", "LENGTH", "REPEATING", "LINELESS_CHARS"]

LENGTH = "length"
REPEATING = "repeating"

#: A counter is not a difference: `echo checking 37` and `echo checking 38` are the same line, so a list that numbers its way through the owner's requests is a list that repeats.
_DIGITS = re.compile(r"\d+")
#: A loop shows when a line ends, so the tail is looked at then; a stretch this long with no line end in it (one very long line) is looked at too, so a loop with no newline is still found.
LINELESS_CHARS = 512
#: How much of the tail is looked for a period in: the block that is repeating ends the text, so its last characters occur once before them, one period back.
_PROBE = 32


def repeats(text: str, *, span: int) -> bool:
    """Does `text` end with one block repeated (digits aside) at least `numbers.REPEAT_COPIES` times and for at least `span` characters? Finds the block by where the last
    `_PROBE` characters occurred before, so it costs a search of the tail and not one per block size. Sees a block up to a quarter of `span`, which a checkpoint's line never is."""
    if len(text) < span:
        return False
    tail = _DIGITS.sub("0", text[-2 * span:])
    at = tail.rfind(tail[-_PROBE:], 0, len(tail) - 1)
    if at < 0:
        return False
    period = len(tail) - min(_PROBE, len(tail)) - at
    copies = max(numbers.REPEAT_COPIES, -(-span // period))
    return len(tail) >= copies * period and tail[-copies * period:] == tail[-period:] * copies


class Runaway:
    """The watch on one summary call: `feed(channel, piece)` is the stream's callback (`metered.streaming(watch=...)`) and answers True when the call is to be stopped, with
    `reason` saying why. Only the answer counts: a model's thinking is not the checkpoint, and the wire's own limit carries its allowance."""

    def __init__(self, *, target: int, cap: int) -> None:
        self._cap_chars, self._span = cap * CHARS_PER_TOKEN, numbers.repeat_chars(target)
        self._chars, self._since, self._tail = 0, 0, ""
        self.reason = ""

    def feed(self, channel: str, piece: str) -> bool:
        if channel != "answer" or self.reason:
            return bool(self.reason)
        self._chars += len(piece)
        self._since += len(piece)
        self._tail = (self._tail + piece)[-2 * self._span:]
        if self._chars > self._cap_chars:
            self.reason = LENGTH
        elif ("\n" in piece or self._since >= LINELESS_CHARS) and self._looks_again():
            self.reason = REPEATING
        return bool(self.reason)

    def _looks_again(self) -> bool:
        self._since = 0
        return repeats(self._tail, span=self._span)
