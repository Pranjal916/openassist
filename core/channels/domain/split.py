"""Long text into messages a platform takes, with code fences closed at a cut and opened again in the next piece.

Each `Piece` is the original's slice (`body`) plus what was added around it (`reopen`, `close`), so `"".join(p.body for p in pieces)` is
the text byte for byte and `p.shown` is what is sent. A cut prefers a blank line, then a line end, then a space, in the back half of the
room. Past `FILE_PAST_PIECES` pieces the answer goes as one `.md` file instead.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass

__all__ = ["FENCE_MAX_RUN", "FILE_NAME", "FILE_PAST_PIECES", "MIN_CHARS", "Piece", "split"]

FILE_PAST_PIECES = 8
FILE_NAME = "answer.md"
#: Below this a fence's own lines could not fit beside any text.
MIN_CHARS = 32
#: The longest backtick or tilde run read as a fence. A longer run is cut as plain text: a fence that long, closed and opened again at
#: every cut, would leave no room in a piece for the text it holds.
FENCE_MAX_RUN = 16
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_LINE = re.compile(r"[^\n]*\n|[^\n]+$")
_BREAKS = ("\n\n", "\n", " ")


@dataclass(frozen=True)
class Piece:
    body: str
    reopen: str = ""
    close: str = ""

    @property
    def shown(self) -> str:
        return self.reopen + self.body + self.close


def split(text: str, max_chars: int) -> tuple[Piece, ...]:
    if max_chars < MIN_CHARS:
        raise ValueError(f"max_chars must be at least {MIN_CHARS}")
    if len(text) <= max_chars:
        return (Piece(text),)
    fences = _Fences(text)
    pieces: list[Piece] = []
    pos, reopen = 0, ""
    while pos < len(text):
        cut, opener, close = _fit(text, pos, reopen, max_chars, fences)
        pieces.append(Piece(text[pos:cut], reopen, close))
        reopen = _reopen(opener, max_chars)
        pos = cut
    return tuple(pieces)


def _fit(text: str, pos: int, reopen: str, max_chars: int, fences: _Fences) -> tuple[int, str, str]:
    """The cut for the piece starting at `pos`, the fence open there, and the closer the piece then needs."""
    room = max_chars - len(reopen)
    while True:
        cut = _cut(text, pos, room)
        if pos < (start := fences.opening_cut(cut)) < cut:    # never inside a fence's opening line: cut before it
            cut = start
        opener = fences.open_at(cut) if cut < len(text) else ""
        close = _closer(opener, text[pos:cut])
        over = len(reopen) + (cut - pos) + len(close) - max_chars
        if over <= 0 or cut - pos <= 1:
            return cut, opener, close
        room = max(1, cut - pos - over)


def _cut(text: str, pos: int, room: int) -> int:
    limit = min(len(text), pos + room)
    if limit == len(text):
        return limit
    window = text[pos:limit]
    for sep in _BREAKS:
        at = window.rfind(sep)
        if at >= room // 2:
            return pos + at + len(sep)
    return limit


def _closer(opener: str, body: str) -> str:
    if not opener:
        return ""
    run = _run(opener)
    return run if body.endswith("\n") else "\n" + run


def _reopen(opener: str, max_chars: int) -> str:
    if not opener:
        return ""
    line = opener + "\n"
    return line if len(line) <= max_chars // 4 else _run(opener) + "\n"


def _run(opener: str) -> str:
    found = re.match(r"`+|~+", opener)
    return found.group(0) if found else "```"


class _Fences:
    """The fence open after each whole line of a text. A cut inside a line counts the lines before it, except inside a fence's opening line:
    the piece then holds part of that fence, so the fence is open there and the piece closes it."""

    def __init__(self, text: str) -> None:
        self._starts: list[int] = []
        self._ends: list[int] = []
        self._open: list[str] = []
        opener = ""
        for line in _LINE.finditer(text):
            opener = _step(opener, line.group(0).rstrip("\r\n"))
            self._starts.append(line.start())
            self._ends.append(line.end())
            self._open.append(opener)

    def open_at(self, cut: int) -> str:
        i = bisect.bisect_right(self._ends, cut)
        before = self._open[i - 1] if i else ""
        if self._opening(i) and cut > self._starts[i]:
            return self._open[i]
        return before

    def opening_cut(self, cut: int) -> int:
        """The start of the fence-opening line `cut` falls inside, or `cut` when it falls inside no such line."""
        i = bisect.bisect_right(self._ends, cut)
        return self._starts[i] if self._opening(i) and cut > self._starts[i] else cut

    def _opening(self, i: int) -> bool:
        return i < len(self._open) and bool(self._open[i]) and not (self._open[i - 1] if i else "")


def _step(opener: str, line: str) -> str:
    found = _FENCE.fullmatch(line)
    if found is None:
        return opener
    run, rest = found.group(1), found.group(2)
    if not opener:
        return line.strip() if len(run) <= FENCE_MAX_RUN else ""
    closes = run[0] == _run(opener)[0] and len(run) >= len(_run(opener)) and not rest.strip()
    return "" if closes else opener
