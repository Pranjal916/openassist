"""The words a turn had already written when it stopped, kept beside why it stopped.

A failed turn's text is why it stopped (first paragraph, then the account), a fixed line, and the words
(`kept_ending`). `split_kept` cuts it at the server's line on the way out (`Message.to_dict`, the `done`
frame), so the page never searches a text. SECURITY: no tool or page text may land in the words. `scrubbed`
drops the colon from any copy of the line in the account (idempotent), and the cut ignores a line inside a
fence (tool output is fenced longer than any backtick run); a fence left open cuts nothing.

`of_a_turn` cleans what goes out (words and answer) as `core.runs.markup` does; why a turn stopped is left as
written.
"""

from __future__ import annotations

import re

from core.runs import markup

__all__ = ["KEPT_WORDS", "done_fields", "kept_ending", "of_a_turn", "scrubbed", "split_kept"]

#: The line between why a turn stopped and the words it had already written. The page draws it as the words' heading.
KEPT_WORDS = "What it had written before it stopped:"
_LINE = f"\n\n{KEPT_WORDS}\n\n"


_COPY = re.compile(re.escape(KEPT_WORDS.removesuffix(":")) + ":+")


def scrubbed(account: str) -> str:
    """`account` with every copy of the fixed line written without its colon, and without any colons that followed it: no text that came from outside can pass as the line the server writes, and
    scrubbing what is scrubbed changes nothing."""
    return _COPY.sub(KEPT_WORDS.removesuffix(":"), account)


def kept_ending(ending: str, kept: str | None) -> str:
    """`ending` (the turn's failure, `exhausted_ending`) and then `kept`, the answer words the owner had already read, after the fixed line. Nothing kept is `ending` alone."""
    kept = (kept or "").strip()
    return f"{scrubbed(ending)}{_LINE}{kept}" if kept else scrubbed(ending)


def _inside_a_fence(text: str) -> bool:
    """Whether `text` ends inside a code fence: a line of three backticks or more opens one, and a line of nothing but at least as many closes it."""
    open_with = 0
    for line in text.split("\n"):
        ticks = len(line) - len(line.lstrip("`"))
        if open_with:
            if ticks >= open_with and ticks == len(line.rstrip()):
                open_with = 0
        elif ticks >= 3:
            open_with = ticks
    return open_with > 0


def split_kept(text: str) -> tuple[str, str]:
    """`text` as why it stopped and the words it had said (empty when none): cut at the first line that is outside every fence, which is the one `kept_ending` wrote."""
    at = text.find(_LINE)
    while at >= 0:
        if not _inside_a_fence(text[:at]):
            return text[:at], text[at + len(_LINE):]
        at = text.find(_LINE, at + 1)
    return text, ""


def of_a_turn(status: str | None, text: str | None) -> tuple[str | None, str]:
    """A turn's text as why it stopped and the words it had said: split only when the turn failed (`status == "error"`), else `text` whole and no words. The one place every
    surface asks, live or replayed, so a reconnected tab is shown what the live stream showed."""
    if status == "error" and text:
        why, kept = split_kept(text)
        return why, markup.for_display(kept) or ""
    return markup.for_display(text), ""


def done_fields(status: str | None, output: str | None) -> dict:
    """`output`, and `kept` when there are words, for a `done` frame: the live chat frame and every frame rebuilt from the `runs` row."""
    why, kept = of_a_turn(status, output)
    return {"output": why, **({"kept": kept} if kept else {})}
