"""The rows that frame a card, and the row that is the call's own.

`gateway/internal/digest` puts rows of its own above what a call wrote: one that says the card runs past its box (`continuesNotice`), one that
says a line was cut (`cutNotice`), one that names a send's recipient block (`goesToPrefix`), and, where the call's first row is not plain, the
call's own `tool(keys)` line (`needsOwnOpener`). The door draws the same rows for a card it draws itself (`approval_card._rendered`). They are
there for the person reading the box. The readers that take ONE line of a card to say what it does (`rulewords._tool_call_sentence`,
`core/views/reads/subagents._card_words`, the CLI's listing) want the call's own first row, not the frame, or `cat café.txt` reads "Runs `Bash(command)`".

THE ROW THAT SAYS A CARD CONTINUES IS A FLOOR. The console measures its real render (`scrollHeight > clientHeight`) and says it itself, outside the
scroller, whatever the padding, the character width or the phone. The gateway's row is for a reader that has no box to measure, so `rows`
counts what the box DRAWS (`drawn_width`) at a height chosen to say it early.

The words, the box, the way a row is counted (and the width of each character) and the headline of each card are the gateway's, pinned by
`gateway/testdata/card-frame.json` (read by `gateway/internal/digest/cardframe_test.go` and `tests/security/test_card_frame.py`).
"""

from __future__ import annotations

import unicodedata

__all__ = ["BOX_ROWS", "ROW_WIDTH", "CONTINUES", "SHORTENED", "GOES_TO_PREFIX", "rows", "drawn_width", "is_frame_row", "split_frame",
           "card_headline"]

#: The rows the action box shows before it scrolls, less one (`ACTION_BOX`'s `max-h-[12.5rem]` is about ten): a floor, and the columns it wraps at,
#: counted low on purpose.
BOX_ROWS = 9
ROW_WIDTH = 60

CONTINUES = "[CONTINUES BELOW: scroll, this card is longer than its box]"
SHORTENED = '[SHORTENED CARD: lines marked "[cut" are in part]'
GOES_TO_PREFIX = "[goes to: "

#: Drawn two columns wide in a monospace box (East Asian wide and fullwidth, and the emoji blocks): the gateway's `wideRanges`.
_WIDE = ((0x1100, 0x115F), (0x2E80, 0x303E), (0x3041, 0x33FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xA000, 0xA4CF), (0xA960, 0xA97F),
         (0xAC00, 0xD7A3), (0xF900, 0xFAFF), (0xFE10, 0xFE19), (0xFE30, 0xFE6F), (0xFF00, 0xFF60), (0xFFE0, 0xFFE6),
         (0x1F300, 0x1F64F), (0x1F680, 0x1F6FF), (0x1F900, 0x1F9FF), (0x1FA70, 0x1FAFF), (0x20000, 0x2FFFD), (0x30000, 0x3FFFD))


def drawn_width(ch: str) -> int:
    """The columns one character takes in the box: the console draws a character that acts (a control, a format character, a separator, any
    space but " ") as its own spelling (`\\t`, `\\x1b`, `\\u200b`: `kernel/lib/visible.ts`); the rest is the character itself, two columns where it
    is wide, none where it is a mark. The gateway's `drawnWidth`."""
    if ch == " ":
        return 1
    if not ch.isprintable():
        if ch in "\t\r":
            return 2
        code = ord(ch)
        return 4 if code < 0x100 else 6 if code < 0x10000 else 10
    if unicodedata.category(ch) in ("Mn", "Me"):
        return 0
    code = ord(ch)
    return 2 if any(low <= code <= high for low, high in _WIDE) else 1


def rows(text: str) -> int:
    """How many rows of `ROW_WIDTH` columns the text takes in the box, counting what the box DRAWS: a newline starts a row and a long line wraps. The
    gateway's `rows`."""
    return sum(max(1, -(-sum(drawn_width(ch) for ch in line) // ROW_WIDTH)) for line in text.split("\n"))


def is_frame_row(row: str) -> bool:
    """Whether a row is one the gateway or the door put above the call's own."""
    return row in (CONTINUES, SHORTENED) or row.startswith(GOES_TO_PREFIX)


def split_frame(action: str) -> tuple[list[str], str]:
    """The frame rows at the top of a card, and the rest of it."""
    lines = (action or "").split("\n")
    at = 0
    while at < len(lines) and is_frame_row(lines[at]):
        at += 1
    return lines[:at], "\n".join(lines[at:])


def card_headline(action: str, tool: str | None = None) -> str:
    """The first row of a card that is the call's own words: past the frame rows, and past the call's own `tool(keys)` line when that line is one
    the gateway ADDED above a row of the call's. A call's natural head (nothing recognised, so the card opens with the tool and the names of its
    arguments, and the next row is the first of them as `name: value`) is the call's own, and stays. A card that is only a head (a call whose
    arguments are all blank) is that head."""
    lines = (action or "").split("\n")
    at = 0
    while at < len(lines) and is_frame_row(lines[at]):
        at += 1
    if tool and at + 1 < len(lines) and lines[at].startswith(f"{tool}(") and lines[at].rstrip().endswith(")") and lines[at + 1].strip():
        keys = [key for key in lines[at].rstrip()[len(tool) + 1:-1].split(", ") if key]
        if not any(lines[at + 1].startswith(f"{key}: ") for key in keys):
            at += 1
    return lines[at] if at < len(lines) else ""
