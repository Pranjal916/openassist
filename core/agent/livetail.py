"""A running command's live tail: the runner's snapshot, cleaned and redacted for the page.

The model never reads this: it goes to `tool_progress` and the replay ring, never messages or the ledger.
Redaction is the stored output's own, so the page shows no secret the record would not.
"""

from __future__ import annotations

import re
import time

from core.db.tool_input import redacted_tool_output
from core.security import metered as metered_mod

__all__ = ["TAIL_LINES", "LINE_CHARS", "EVERY_S", "CARRY_BYTES", "clean", "LiveTail"]

#: The most lines one frame carries (the page draws the last 5, "show all" draws these), and the most characters one line keeps.
TAIL_LINES = 40
LINE_CHARS = 500

#: The runner's own limit (`protocol.SNAPSHOT_EVERY_S`), held again here: a frame per call at most every this many seconds.
EVERY_S = 0.5

#: CSI (colours, cursor moves), OSC (titles, links) and the two-byte escapes, as a terminal program prints them with `TERM=dumb` or not.
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]")
#: Every control character but tab, newline and carriage return (read below).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


#: How many pieces past its name a secret shape reaches (`authorization`'s quote, colon, scheme, value).
#: A name cut off by the tail's start leaves its value within this many pieces, unseen by the shapes.
_CUT_REACH = 4
#: What a tail keeps of the snapshots before it, for the shapes to read (`LiveTail`): twice the runner's window.
CARRY_BYTES = 8192
_PIECE = re.compile(r"\S+")


def clean(tail: bytes, total: int) -> list[str]:
    """Clean a tail: whole lines only, redacted before any cut, nothing a cut-off secret name could precede.

    ANSI and control characters go, a `\r` rewrite keeps its last state, the whole is redacted; mid-stream,
    lines up to the first `_CUT_REACH` pieces are dropped, the last line waits for its newline, lines are cut
    at `LINE_CHARS`, and the last `TAIL_LINES` stay."""
    raw = [_CONTROL.sub("", line.rstrip("\r").rsplit("\r", 1)[-1]) for line in _ANSI.sub("", tail.decode(errors="replace")).split("\n")]
    text = redacted_tool_output("\n".join(raw))
    if total > len(tail):
        reach = 0
        for n, piece in enumerate(_PIECE.finditer(text), 1):
            reach = piece.end()
            if n == _CUT_REACH:
                break
        after = text.find("\n", reach)
        text = text[after + 1:] if after >= 0 else ""
    text = text[:text.rfind("\n")] if "\n" in text else ""
    if not text:
        return []
    shown = text.split("\n")
    return [line if len(line) <= LINE_CHARS else line[:LINE_CHARS] + "…" for line in shown[-TAIL_LINES:]]


class LiveTail:
    """`on_output` for one call: each snapshot cleaned and sent as `tool_progress`, at most every `EVERY_S`, never repeated.

    A failure is swallowed: an unseen tail never fails the command."""

    def __init__(self, trace_id: str, span_id: str, clock=time.monotonic) -> None:
        self.trace_id, self.span_id, self.clock = trace_id, span_id, clock
        self.sent_at: float | None = None
        self.last: list[str] | None = None
        #: Up to `CARRY_BYTES` of bytes already seen, prepended to the next snapshot so a cut name is seen whole.
        self.carry, self.seen = b"", 0

    def __call__(self, tail: bytes, total: int, lines: int) -> None:
        start = total - len(tail)
        if self.seen - len(self.carry) <= start <= self.seen <= total:
            tail = (self.carry[:len(self.carry) - (self.seen - start)] + tail)[-CARRY_BYTES:]
        self.carry, self.seen = tail, total
        now = self.clock()
        if self.sent_at is not None and now - self.sent_at < EVERY_S:
            return
        shown = clean(tail, total)
        if not shown or shown == self.last:
            return
        self.sent_at, self.last = now, shown
        metered_mod.tool_progress(self.trace_id, self.span_id, shown, lines, total)
