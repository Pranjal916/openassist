"""The tool outputs a checkpoint stands in for, one line each, so a chat that was summarised can still read them back. A pass removes the messages that named an output's ref (a preview's note, a
stub); `recall_output` needs that ref, so without a line here the model can only guess one."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import NamedTuple

from core.compaction.domain import anchors, checkpoint, clear, inline, units
from core.compaction.domain.units import Msg
from core.types import CONTEXT_CALL

__all__ = ["HEADING", "LISTED_OVER", "Output", "listed", "build", "without_heading"]

HEADING = "Tool outputs set aside, each read with recall_output(ref, offset, limit):"
#: An output is listed when the conversation held only part of it (a preview or a stub) and the whole is longer than a preview: a shorter one is in the checkpoint's own words or its anchors.
LISTED_OVER = inline.PREVIEW_CHARS
_WHAT_CHARS = 100
_MORE = "({} more are not listed.)"
#: The longest ref a line carries, and no ref has a space or a quote: a call id is a few dozen characters, and a longer one would cost every smaller line its place.
_REF_CHARS = 120
#: The most characters a line's size has after its first digit (digits and commas): `int()` of a run of thousands of digits is a `ValueError`, and no output is that long.
_SIZE_DIGITS = 14
_REF = re.compile(rf'[^"\s]{{1,{_REF_CHARS}}}')
_LINE = re.compile(rf'^- (?P<what>.+) returned (?P<chars>\d[\d,]{{0,{_SIZE_DIGITS}}}) characters: recall_output\("(?P<ref>[^"\s]{{1,{_REF_CHARS}}})"\)$', re.MULTILINE)


class Output(NamedTuple):
    """One listed output: the ref `recall_output` takes, how long the whole was, and what ran."""

    ref: str
    chars: int
    what: str

    def line(self) -> str:
        return f'- {self.what} returned {self.chars:,} characters: recall_output("{self.ref}")'


def _same(text: str) -> str:
    return text


def without_heading(words: str) -> str:
    """`words` (what the summariser wrote) with the list's heading taken out. The list `build` makes ends the checkpoint, so the last heading is the loop's own; a heading the model copied into
    its own words, when there was no list to write, would be read next pass as the list (`listed`), and what it names carried forward as the loop's."""
    return words.replace(HEADING, "")


def listed(text: str) -> list[Output]:
    """The outputs a checkpoint's own list names, oldest first: what follows the LAST heading, so a line the model copied into its own words above it is not read as the list. A checkpoint a
    replay wrote with datamarking on (`OPENASSIST_DATAMARK`, spaces rewritten) has no readable list, and an earlier list is then not carried forward."""
    _, found, after = text.rpartition(HEADING)
    if not found:
        return []
    return [Output(m["ref"], int(m["chars"].replace(",", "")), m["what"]) for m in _LINE.finditer(after)]


def _part_of(content: str) -> int:
    """How long the whole output was when the conversation holds only a preview or a stub of it, else 0."""
    if clear.is_stub(content):
        return clear.stub_chars(content)
    return inline.whole_length(content) if inline.was_cut(content) else 0


def _held(folded: Sequence[Msg], scrub: Callable[[str], str]) -> list[Output]:
    """The outputs of the tool results in `folded` that the conversation holds only part of, oldest first."""
    calls = units.calls_by_id(folded)
    out: list[Output] = []
    for message in folded:
        content = message.get("content")
        if message.get("role") != "tool" or not isinstance(content, str):
            continue
        call_id = str(message.get("tool_call_id") or "")
        name, arguments = calls.get(call_id, (str(message.get("name") or ""), {}))
        name = str(message.get("name") or name)
        if name in (clear.RECALL, CONTEXT_CALL) or (chars := _part_of(content)) <= LISTED_OVER:
            continue                    # a recalled page is never cut again, what the system looked up has no output to read back, and a short one needs no list
        ref = str(message.get("ref") or call_id)
        if not _REF.fullmatch(ref):
            continue                    # a ref a line cannot carry is one `recall_output` was never given
        what = f"{name or 'a tool'}{clear.said(arguments, scrub)}"[:_WHAT_CHARS].replace("\n", " ")
        out.append(Output(ref, chars, what))
    return out


def build(folded: Sequence[Msg], *, max_chars: int, redact: Callable[[str], str] = _same) -> str:
    """The list for what a pass folds, '' when there is nothing to list: the lists of the checkpoints in `folded` (an earlier pass's), then the outputs of its own tool results, oldest first.

    WITHIN `max_chars` THE LARGEST STAY, because the bigger the output the less of it a checkpoint can carry; the line after says how many were left out. What ran is cut to a line, and
    passes `redact` first with any bare hex key or token then taken out (as the fallback checkpoint's calls are), because the line outlives the call it quotes. A CARRIED LINE IS PASSED
    THROUGH IT AGAIN: a checkpoint is text a model wrote, parsed here as structure, so a line that got in unscrubbed would otherwise ride through every later pass."""
    def scrub(text: str) -> str:
        return anchors.without_bare_secrets(redact(text))

    items: dict[str, Output] = {}
    for message in folded:
        if checkpoint.is_summary(message):
            items.update((o.ref, o._replace(what=scrub(o.what)[:_WHAT_CHARS])) for o in listed(str(message.get("content") or "")))
    items.update((o.ref, o) for o in _held(folded, scrub))
    every = list(items.values())
    room = max_chars - len(HEADING) - 1
    if not every or room <= 0:
        return ""
    cost = [len(o.line()) + 1 for o in every]
    if sum(cost) <= room:
        kept, more = list(range(len(every))), ""
    else:
        kept, spent = [], 0
        for i in sorted(range(len(every)), key=lambda at: (-every[at].chars, -at)):
            if spent + cost[i] <= room - len(_MORE.format(len(every))) - 1:
                kept.append(i)
                spent += cost[i]
        more = _MORE.format(len(every) - len(kept))
        kept.sort()
    if not kept:
        return ""
    return "\n".join([HEADING, *(every[i].line() for i in kept), *([more] if more else [])])
