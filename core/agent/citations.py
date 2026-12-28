"""Source numbers: every tool result a model reads opens with `[Source n]`, so its answer can cite `[n]`.

The server's list is the control; `defuse` is best effort. A tool result is a stranger's text that could
type `[Source 1]`, so look-alikes are defused before the real header is written, but homoglyphs get
through: a chip is bound only to the list `core/views/reads/citations.py` serves for the run, never to what the
model read.

The number is stored when the row is written (`Event.source`, migration 123), not recounted: audit
folding rewrites `events.allowed` and `status`, and local servers reuse call ids, so a recount drifts
(`tests/agent/test_citations.py`). Refused, held, challenged, skipped or failed calls get no number and open
with `NOT_A_SOURCE` instead, so a `[n]` on one is past every number given (`core/runs/markup.py`, `invented`).
"""

from __future__ import annotations

import re

__all__ = ["Book", "NOT_A_SOURCE", "defuse", "numbered", "told", "given_before"]

#: The first line of a result that has no number.
NOT_A_SOURCE = "Failed step, not a source"

#: Whitespace and zero-width and bidi format characters, written as escapes so they are visible here.
_INVISIBLE = r"\u200b-\u200f\u202a-\u202e\u2060-\u2064\u00ad\ufeff"
_GAP = rf"[\s{_INVISIBLE}]*"
_ZERO_WIDTH = rf"[{_INVISIBLE}]*"
_WORD = _ZERO_WIDTH.join("source")
#: `[Source 7]` in any case, with `#` or `:`, in ASCII, full-width or CJK brackets; single-class gaps keep the match linear.
_OPEN = r"[\[\uff3b\u3010\u3014]"
_CLOSE = r"[\]\uff3d\u3011\u3015]"
_HEADER_LOOKALIKE = re.compile(rf"{_OPEN}{_GAP}{_WORD}{_GAP}(?:[:#.]{_GAP})?(\d+){_GAP}{_CLOSE}", re.IGNORECASE)


def defuse(text: str) -> str:
    """`text` with every look-alike of the `[Source n]` header written as `(source n)`."""
    return _HEADER_LOOKALIKE.sub(r"(source \1)", text)


def numbered(n: int, text: str) -> str:
    """A result as the model reads it: its source number, then its words."""
    return f"[Source {n}]\n{defuse(text)}"


def told(text: str) -> str:
    """A tool message's words as the model reads them: a numbered result as it is, anything else under `NOT_A_SOURCE`."""
    return text if text.startswith("[Source ") else f"{NOT_A_SOURCE}\n{text}"


class Book:
    """The numbers handed out so far in one conversation's transcript, across the legs of a run and the runs before it."""

    def __init__(self, given: int = 0) -> None:
        self.given = given

    def claim(self) -> int:
        """The next number."""
        self.given += 1
        return self.given


def given_before(conn, trace_id: str) -> int:
    """The highest number handed out before this leg, across its run and its conversation's earlier runs.

    The model sees those results again, so numbers must not repeat in one transcript."""
    row = conn.execute(
        "SELECT COALESCE(MAX(t.source), 0) FROM tool_outputs t WHERE t.trace_id = ? OR t.trace_id IN ("
        "  SELECT r.trace_id FROM runs r WHERE r.conversation_id IS NOT NULL AND r.conversation_id = ("
        "    SELECT conversation_id FROM runs WHERE trace_id = ?))", (trace_id, trace_id)).fetchone()
    return int(row[0])
