"""When a person says "remember this" or "forget …", it happens: not left to the model.

Local models often skip the write tool, and someone typing "remember this: …" has already chosen the fact.
So an explicit imperative is carried out by script before the turn (`core/chat.py`), and the turn is told.
High precision, low recall: only an imperative at the start matches; a miss costs nothing, as
`memory_write` is still the model's. It is the owner's instruction, not a model's, so it does not pass the
gateway, and it is recorded in `memory_writes` like every write.
"""

from __future__ import annotations

import re
import sqlite3

from core.memory.domain import claimtext

__all__ = ["fact_in", "forget_in", "owner_words", "PREAMBLES", "FORGETS"]

#: The imperatives, anchored at the start ("I should remember to…" does not match); the rest is the note.
PREAMBLES = (
    r"remember(?:\s+(?:this|that|it))?",
    r"please\s+remember(?:\s+(?:this|that|it))?",
    r"keep\s+(?:this|that|it)(?:\s+in\s+mind)?",
    r"note\s+(?:this|that|it)\s+down",
    r"make\s+a\s+note(?:\s+(?:of|that))?",
    r"save\s+(?:this|that|it)",
    r"don'?t\s+forget(?:\s+that)?",
    r"file\s+(?:this|that|it)(?:\s+away)?",
)

#: Asides that belong to the instruction, not the fact ("for me", "please", a following "that").
_ASIDES = r"(?:(?:\s*,\s*|\s+)(?:for\s+(?:me|later|next\s+time|the\s+future)|please)\b)*(?:\s+that\b)?"

_ASKED = re.compile(
    r"^\s*(?:" + "|".join(PREAMBLES) + r")" + _ASIDES + r"\s*[:,\-—]?\s*(?P<fact>.+)$",
    re.IGNORECASE | re.DOTALL)

#: Shorter than this, the "fact" is a fragment of the instruction.
MIN_FACT_CHARS = 12

#: A sentence already ended: a full stop, "!", "?" or "…", and any closing quote or bracket after it.
_ENDED = re.compile(r"[.!?…][\"'”’)\]]*$")


def _sentence(fact: str) -> str:
    """`fact` as a sentence: an all-lowercase first word capitalised, a full stop added."""
    first = fact.split(" ", 1)[0]
    if first.islower() and first[:1].isalpha():
        fact = fact[:1].upper() + fact[1:]
    return fact if _ENDED.search(fact) else f"{fact}."


def fact_in(text: str) -> str | None:
    """The fact in an explicit remember instruction, as one sentence, or `None`.

    The person's own words without the imperative, its asides or a closing "just save it"; never
    rephrased.
    """
    match = _ASKED.match(text or "")
    if not match:
        return None
    fact = claimtext.without_save_tail(" ".join(match.group("fact").split())).strip(" .,:;-—")
    # A MESSAGE THAT IS ONLY AN INSTRUCTION HAS NO FACT IN IT: "remember: just save it" keeps nothing, and the turn goes to the model as it would have.
    if claimtext.only_tells_how_to_save(fact):
        return None
    # A question is never a fact, even behind the imperative.
    if fact.endswith("?"):
        return None
    return _sentence(fact) if len(fact) >= MIN_FACT_CHARS else None


#: "forget …" and its plain synonyms, anchored at the start like the preambles above.
FORGETS = (
    r"forget(?:\s+(?:about|that))?",
    r"please\s+forget(?:\s+(?:about|that))?",
    r"(?:that'?s|this\s+is)\s+(?:no\s+longer|not)\s+true\s*:",
    r"stop\s+remembering(?:\s+that)?",
)

_FORGET = re.compile(
    r"^\s*(?:" + "|".join(FORGETS) + r")\s*[:,\-—]?\s*(?P<what>.+)$",
    re.IGNORECASE | re.DOTALL)


def forget_in(text: str) -> str | None:
    """The words an explicit "forget …" names, or `None`; `folder.find_claims` decides what they strike."""
    match = _FORGET.match(text or "")
    if not match:
        return None
    what = " ".join(match.group("what").split()).strip(" .,:;-—?")
    return what if len(what) >= 3 else None


def owner_words(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """What the owner said to this run (its anchor message and `run_inbox`); None for a run answering no owner message."""
    try:
        asked = conn.execute("SELECT m.content FROM runs r JOIN messages m ON m.id = r.anchor_message_id "
                             "WHERE r.trace_id = ? AND m.role = 'user'", (trace_id,)).fetchone()
        if asked is None:
            return None
        sent = conn.execute("SELECT text FROM run_inbox WHERE trace_id = ? ORDER BY id", (trace_id,)).fetchall()
    except sqlite3.Error:
        return None
    return "\n".join(str(said[0] or "") for said in (asked, *sent))
