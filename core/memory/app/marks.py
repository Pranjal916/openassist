"""Which of the owner's text is private: the spans the console keys into marks.

Marked: the owner's own and imported claims and prose in every note outside `sources/`, people's names and
aliases, and under `sources/` the owner's personal mail and events. Left out: `[outside]` and `[tainted-derived]`
claims (a stranger chose those words, and marks would let a page steer which searches ask), bulk mail,
`INDEX.md` and `PENDING-HEAD.md`. A claim's source tag is not the owner's text. Pure over the notes handed in.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any

from core.memory.domain import claimid, lineage
from core.memory.domain.shapes import PENDING_FILE, SOURCES_DIR, PrivateSpan

__all__ = ["spans"]

_GENERATED = ("INDEX.md", PENDING_FILE)
#: The labels a mail provider's own sorting gives mail nobody wrote to the owner, as the retired sync stored them.
_BULK_LABELS = frozenset({"CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_UPDATES",
                          "CATEGORY_FORUMS", "SPAM", "TRASH"})
#: A sender nobody can write back to, and the footer of mail sent to a list.
_AUTOMATED = re.compile(r"(?i)\b(?:no-?reply|do-?not-?reply|mailer-daemon|newsletter|notifications?|"
                        r"marketing)@")
_LIST_FOOTER = re.compile(r"(?i)\bunsubscribe\b|\bmanage (?:your )?(?:email )?preferences\b|"
                          r"\bview (?:this )?(?:email )?in (?:your )?browser\b")
#: The end of a claim's source tag as the writers spell it, and a struck line's `~~ superseded <day>`.
_TAG_DAY = re.compile(r",\s*\d{4}-\d{2}-\d{2}(?:~~ superseded \d{4}-\d{2}-\d{2}(?: \(.*\))?)?\s*$")


def spans(notes: Iterable[Any]) -> Iterator[PrivateSpan]:
    for note in notes:
        parts = note.path.split("/")
        if note.path in _GENERATED:
            continue
        if parts[0].casefold() == SOURCES_DIR:
            yield from _synced(note, parts)
            continue
        if person := claimid.person_of(note.path):
            names = {text.casefold(): text for text in (person.replace("-", " "), note.title, *note.aliases)}
            yield from (PrivateSpan("name", text, note.path) for text in names.values())
        yield from _lines(note.body, note.path)


def _synced(note: Any, parts: list[str]) -> Iterator[PrivateSpan]:
    """A note under `sources/<folder>/` is marked unless it is bulk mail (a `From:` first line and bulk signs)."""
    if len(parts) < 3 or (_is_mail_shaped(note) and _is_bulk(note)):
        return
    source = f"{SOURCES_DIR}/{parts[1].casefold()}"
    yield PrivateSpan("text", note.title, source)
    yield from _lines(note.body, source)


def _is_mail_shaped(note: Any) -> bool:
    """The retired sync wrote a mail note's body as `From: <sender>`, a blank line, then the message."""
    return note.body.startswith("From:")


def _is_bulk(note: Any) -> bool:
    labels = {label.upper() for label in note.labels}
    if labels & _BULK_LABELS:
        return True
    sender = note.body.split("\n", 1)[0]                  # the sync's own first line: `From: …`
    return "SENT" not in labels and bool(_AUTOMATED.search(sender) or _LIST_FOOTER.search(note.body))


def _lines(body: str, source: str) -> Iterator[PrivateSpan]:
    for line in body.split("\n"):
        if text := _claim_text(line.strip()):
            yield PrivateSpan("text", text, source)


def _claim_text(line: str) -> str:
    """A claim line's text without its tag, "" from outside, any other line whole; only a writer-form tag is cut."""
    if not line.startswith("- "):
        return line
    text, _, tag = line[2:].rpartition(" — ")
    label = lineage.of(tag)
    if not text or not (label or _TAG_DAY.search(tag)):
        return line[2:]
    return "" if label in (lineage.OUTSIDE, lineage.DERIVED) else text
