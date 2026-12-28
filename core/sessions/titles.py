"""What a conversation may be called: rules about strings, with no store behind it.

Nothing here touches the database: `sessions` imports this, never the reverse; `resanitise_titles` stays
with the store. A name is `title_from` the first message, no model asked; an opener that names nothing
("hi") gives way to the first that does (`is_thin`, `title_of`). `tests/api/test_frontdoor.py` grep-guards
two deleted names, so this does not spell them. `tests/sessions/test_session_titles.py` covers the rules.
"""

from __future__ import annotations

import re

__all__ = ["title_from", "is_thin", "title_of"]


#: Markup stripped from the front of a derived title only: a `#` inside a sentence is a word.
_LEADING_MARKUP = re.compile(r"^(?:\s+|#{1,6}\s+|[>*+\-]\s+|`{1,3}|\d+\.\s+)+")


def title_from(text: str, limit: int = 60) -> str:
    """A conversation's name, derived from its first message.

    Sanitised at naming, not at render, so the stored title is clean everywhere and `resanitise_titles`
    compares the same string. The first non-empty line, so a fenced opener is named by its content.
    """
    lines = [line for line in (text or "").splitlines() if line.strip()]
    first = lines[0] if lines else ""
    cleaned = _LEADING_MARKUP.sub("", first).strip()
    # A line of only markup (a bare fence) falls back to the next one.
    if not cleaned and len(lines) > 1:
        cleaned = _LEADING_MARKUP.sub("", lines[1]).strip()
    one_line = " ".join(cleaned.split())
    return (one_line[:limit].rstrip() + "…") if len(one_line) > limit else one_line


#: What an opener says when it says nothing about the conversation: a greeting, a thanks, a test. Compared lower-cased with its punctuation off.
_SAYS_NOTHING = frozenset({
    "hi", "hii", "hello", "hey", "heya", "hiya", "yo", "sup", "howdy", "hi there", "hello there", "hey there", "good morning", "good afternoon",
    "good evening", "morning", "evening", "thanks", "thank you", "ty", "ok", "okay", "k", "test", "testing", "ping", "hmm", "?", "help",
    "are you there", "you there", "hi claude", "hello claude", "hey claude",
})


def is_thin(title: str) -> bool:
    """A derived name that names nothing (a chat stayed "hi" after 22 turns): a greeting or a filler, or nothing at all. A short
    name that is a subject ("Kubernetes", "taxes") is not thin, so it is never swapped for a later line."""
    said = " ".join("".join(ch for ch in (title or "").lower() if ch.isalnum() or ch.isspace() or ch == "?").split())
    return not said or said.strip("?") in _SAYS_NOTHING or said in _SAYS_NOTHING


def title_of(said: list[str]) -> str:
    """A conversation's derived name from what the owner said, in order: the first message that names something, else the first message.
    No model (a conversation's name is a script's job, see the header): "hi" then "how do git refs work?" is called "how do git refs work?"."""
    names = [title_from(text) for text in said]
    return next((name for name in names if not is_thin(name)), names[0] if names else "")
