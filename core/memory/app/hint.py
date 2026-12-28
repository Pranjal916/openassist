"""The line a turn is handed in place of the notes its search found only loosely (`rank.loose`).

A loose claim is not handed over: its note is NAMED, and the model opens it with `memory_read` (or looks with `memory_search`) if the question needs it.
So a research question that pulls in a note it is not about gives the chat no private read, and its tasks' web searches stay card-free, while a note the
model does open is a private read of the chat like any other (the sentinel sees the tool call). A note the push is sure of is still handed over and told
(`core.agent.loop.run._hits`).

A NAME CAN CARRY A PRIVATE VALUE: a person note's path and title are the person's name, and a mail's subject can hold an account or an address. A note
whose title or path yields a mark of class `i`, `d`, `e` or `n` (`core.security.privatemarks.grams`: an ID, a long number, an address, a person's name or
alias) is not named, only counted, and so is every person note. Class `p` (four words in a row) is left out on purpose: every title of four words carries one.
"""

from __future__ import annotations

import functools
from collections.abc import Iterable, Sequence

from core.memory.domain import claimid
from core.security import privatemarks

__all__ = ["HINT_NOTES", "TITLE_CHARS", "line", "named_grams", "private_name"]

#: The most notes one hint names: the push's own lines cap it anyway (`lines_per_turn`), and a long list reads as a reading list.
HINT_NOTES = 4
#: A title is cut to this many characters: a mail's subject is a stranger's words.
TITLE_CHARS = 60
#: The mark classes a shown name may not carry.
_PRIVATE = frozenset("ide")


@functools.lru_cache(maxsize=1)
def _common() -> frozenset[bytes]:
    return privatemarks.common_list()[1]


def named_grams(names: Iterable[str]) -> frozenset[bytes]:
    """Every `n` mark the owner's people's names and aliases yield, as the marks file holds them."""
    common = _common()
    return frozenset(gram for name in names for _cls, gram in privatemarks.grams(privatemarks.NAME, name, common))


def private_name(text: str, names: frozenset[bytes]) -> bool:
    """Whether `text` (a note's title or path) yields a mark of class `i`, `d` or `e`, or a person's name (`n`) out of `names` (`named_grams`)."""
    common = _common()
    if any(cls in _PRIVATE for cls, _gram in privatemarks.grams(privatemarks.TEXT, text, common)):
        return True
    return any(gram in names for _cls, gram in privatemarks.grams(privatemarks.NAME, text, common))


def line(notes: Sequence[tuple[str, str]], names: frozenset[bytes]) -> tuple[str, tuple[str, ...]]:
    """`(the hint, the paths it names)` for the loose hits' `notes`, `(path, title)` in rank order, one each; `("", ())` for none."""
    shown: list[str] = []
    named: list[str] = []
    hidden = 0
    for path, title in notes[:HINT_NOTES]:
        if claimid.person_of(path) or private_name(path, names) or private_name(title, names):
            hidden += 1
            continue
        named.append(path)
        label = _clean(title)
        shown.append(f"`{path}`" + (f" ({label})" if label and any(c.isalpha() for c in label) else ""))
    if not shown and not hidden:
        return "", ()
    more = f"{hidden} note{'s' if hidden != 1 else ''} whose name is private"
    if not shown:
        return f"Notes that may bear on this, not opened: {more}. If the question needs one, `memory_search` finds it.", ()
    tail = f", and {more} (`memory_search` finds {'them' if hidden != 1 else 'it'})" if hidden else ""
    return (f"Notes that may bear on this, not opened: {', '.join(shown)}{tail}. If the question needs one, `memory_read` opens it.",
            tuple(named))


def _clean(title: str) -> str:
    """A title fit for one line between parentheses: no backtick, bracket or line break, cut to `TITLE_CHARS`."""
    flat = " ".join(str(title or "").replace("`", "'").replace("(", " ").replace(")", " ").replace("<", " ").replace(">", " ").split())
    return flat[:TITLE_CHARS].rstrip()
