"""A tool's description as a card may show it. The description is the server's own text, so only a line of it reaches a card: its
first, printable characters only, cut where a reader can see it was cut. A plugin's own one line (`summary`) is cleaned the same way."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from core.workload import invisible

__all__ = ["NONE", "SUMMARY_MAX", "first_line", "first_lines", "listed", "one_line", "summary"]

_LINE_MAX = 160
#: What `first_line` says of a description that has none.
NONE = "(no description)"
#: A plugin's one line is at most this long: the spec's `summary` and the tool catalogue's cut (`core.tools.discovery.SUMMARY_CHARS`, pinned equal by a test).
SUMMARY_MAX = 100


#: The Default_Ignorable_Code_Point characters that are not category C (those are spaces in `one_line`): the combining grapheme joiner, the Hangul and Khmer fillers, the Mongolian
#: and the ordinary variation selectors. Each draws nothing and is neither a control nor unprintable, so a run of them is text a reader cannot see and a model can read.
#: The card writes the same set out (`frontend/src/kernel/lib/visible.ts`).
_HIDDEN = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180d\u180f\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")


def _cut(line: str, limit: int) -> str:
    """`line` as it is, or cut at a word so that it and its ellipsis fit `limit`: a cut says it is one."""
    return line if len(line) <= limit else line[:limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def first_line(tool: Mapping[str, Any]) -> str:
    lines = str(tool.get("description") or "").strip().splitlines()
    line = _cut("".join(c for c in (lines[0] if lines else "") if c.isprintable() and not _HIDDEN.match(c)).strip(), _LINE_MAX)
    return line or NONE


def one_line(text: str) -> str:
    """`text` as one line: an invisible character that is no control (`_HIDDEN`) is dropped, a control, format or line-break character is a space, and runs of space are one."""
    spaced = "".join(" " if unicodedata.category(c).startswith("C") else c for c in _HIDDEN.sub("", text))
    return " ".join(spaced.split())


def summary(text: str) -> str:
    """What a plugin's server says it is for, as one line (`one_line`) of at most `SUMMARY_MAX` characters, cut at a word. Empty for no text, or for `first_line`'s word
    for none, so that a placeholder is never kept as if it were a description."""
    one = one_line(text)
    return "" if one == NONE else _cut(one, SUMMARY_MAX)


def listed(text: str) -> str:
    """A tool's whole description as the agent lists it to the model: without the invisible set (`core.workload.invisible`) and the filler set
    (`_HIDDEN`). The filler only here, never in a schema or an answer, since it holds the variation selectors an emoji is spelt with."""
    return _HIDDEN.sub("", invisible.clean(text)[0])


def first_lines(pinned_tools: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Each advertised tool's `first_line`, by name."""
    return {str(tool.get("name")): first_line(tool) for tool in pinned_tools}
