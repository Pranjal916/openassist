"""What the system takes a turn to be, compiled by rules from the owner's own words: `compile(text, today) -> TurnIntent`.

Pure, no model, before the first token, on the owner's message alone; it never rewrites their words. Stored
as `runs.intent` (migration 153), printed by `openassist run -v`.

The search decision defaults to retrieving and every rule narrows the skip: a wrong skip of a question
about the owner's world is answered from nothing, a wrong retrieve costs a second. Three kinds skip: a task with
its own payload, bare courtesy, a question about this machine. `tests/context/test_turnintent.py` pins 150 turns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

__all__ = ["TurnIntent", "compile", "Kind", "Wants"]

#: `empty`, `payload`, `own_world`, `courtesy`, `about_itself`, or `open` (anything else, which retrieves).
Kind = Literal["empty", "payload", "own_world", "courtesy", "about_itself", "open"]
#: What context the turn wants looked up before the model starts.
Wants = Literal["notes", "none"]

_SKIPS: frozenset[str] = frozenset({"payload", "courtesy", "about_itself"})
#: Kinds whose words name no task a plugin tool could do.
_NO_TOOL_WORDS: frozenset[str] = frozenset({"empty", "courtesy", "about_itself"})


@dataclass(frozen=True)
class TurnIntent:
    kind: Kind
    wants: Wants
    #: The owner's instruction (payload cut out), as a tool search would run on it; empty when there is no task.
    tool_queries: tuple[str, ...] = ()

    @property
    def searches(self) -> bool:
        """Whether this turn pays for a memory prefetch."""
        return self.wants != "none"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "wants": self.wants, "tool_queries": list(self.tool_queries)}

    @classmethod
    def from_dict(cls, data: dict) -> TurnIntent:
        return cls(kind=data["kind"], wants=data["wants"], tool_queries=tuple(data.get("tool_queries") or ()))

    def line(self) -> str:
        """The one line the trace says about the turn."""
        queries = "; ".join(repr(q) for q in self.tool_queries) or "-"
        return f"kind={self.kind} wants={self.wants} tool_queries={queries}"


# --------------------------------------------------------------------------- the owner's world, and the machine

#: The guard: any claim on the owner's own world forces the search. Blunt on purpose (a bare `my` is
#: enough); the nouns are the system's own furniture only.
ABOUT_HIS_WORLD = re.compile(
    r"\b(my|mine|our|ours|i|i'm|i've|i'd|me)\b"
    r"|\b(note|notes|memory|vault|inbox|mail|email|calendar|meeting|"
    r"invoice|tax|finance|financial|lease|filing)\b",
    re.IGNORECASE,
)

#: Questions about the machine itself, which want no note.
ABOUT_ITSELF = re.compile(
    r"\b(your (capabilit|abilit|architecture|routing|rules|model|design|internals|"
    r"limits|tools|skills|version|instructions))"
    r"|\bwhat (can|could) you (do|help)"
    r"|\bwho are you\b|\bwhat are you\b"
    r"|\b(are|do|can|could) you (a|an|able|run|running|capable|self|aware)\b"
    r"|\bchanges (on|to) you\b|\byour (own )?(code|repo|repository|source)\b",
    re.IGNORECASE,
)

#: Bare courtesy as a whole turn (`fullmatch`, so "thanks, now…" is not this).
COURTESY = re.compile(
    r"(hi|hey|hello|yo|thanks|thank you|thankyou|ta|cheers|ok|okay|k|cool|nice|great|"
    r"good morning|good afternoon|good evening|morning|night|goodnight|bye|goodbye)"
    r"[\s!.,?…]*",
    re.IGNORECASE,
)

# --------------------------------------------------------------------------- a task that brings its own subject

# A straight single quote counts only when not adjacent to a word character, so contractions and
# possessives are not quotes. Curly quotes need no guard.
_QUOTED = re.compile(
    r'"([^"]{12,})"'
    r'|“([^”]{12,})”'
    r"|(?<![\w'])'([^']{12,})'(?![\w])"
)
_QUOTE_MARKS = "\"'“”‘’"
_STOPWORDS = frozenset(
    "this that these those with from into about have has been were was the and for "
    "your you not but all any one two can will would should could there their they".split()
)

# "Look it up" phrases, checked on the instruction half only, never the payload.
_LOOKS_OUTWARD = re.compile(
    r"\b(my notes?|my brain|notes say|second brain|what did i|when did i|do i have|"
    r"remind me|recall|look up|search|from my|in my|history|previously|earlier|"
    r"last (week|month|year|time)|according to my)\b",
    re.IGNORECASE,
)


def _distinctive(text: str) -> set[str]:
    """The words worth counting: four letters or more and not a stopword, and every number."""
    words = re.findall(r"[A-Za-z0-9][\w.\-/]*", text.lower())
    return {w for w in words if (len(w) >= 4 and w not in _STOPWORDS) or any(c.isdigit() for c in w)}


def _payloads(raw: str) -> list[str]:
    """Content the owner supplied for the task to operate ON, as opposed to instructions: quoted, or after a blank line."""
    found = [next(g for g in m.groups() if g) for m in _QUOTED.finditer(raw)]
    chunks = [c.strip() for c in re.split(r"\n\s*\n", raw) if c.strip()]
    if len(chunks) > 1:
        found.extend(c for c in chunks[1:] if len(c) >= 24)
    return [p for p in found if len(_distinctive(p)) >= 3]


def _instruction(raw: str, payloads: list[str]) -> str:
    """The owner's words with every supplied payload cut out."""
    for payload in payloads:
        raw = raw.replace(payload, " ")
    return raw


# --------------------------------------------------------------------------- the record


def _kind(text: str, payloads: list[str], instruction: str) -> Kind:
    """The order is the decision: empty, then payload (a quoted page's `my` is not the owner's), then the guard, then courtesy and the machine."""
    if not text:
        return "empty"
    if payloads and not _LOOKS_OUTWARD.search(instruction):
        return "payload"
    if ABOUT_HIS_WORLD.search(text):
        return "own_world"
    if COURTESY.fullmatch(text):
        return "courtesy"
    if ABOUT_ITSELF.search(text):
        return "about_itself"
    return "open"


def compile(text: str, today: date) -> TurnIntent:
    """The intent of one turn from the owner's words; `today` anchors time words (no window is held yet)."""
    raw = text or ""
    payloads = _payloads(raw)
    instruction = _instruction(raw, payloads)
    kind = _kind(raw.strip(), payloads, instruction)
    query = " ".join(w for w in instruction.split() if w.strip(_QUOTE_MARKS))   # the marks a cut payload left behind
    return TurnIntent(
        kind=kind,
        wants="none" if kind in _SKIPS else "notes",
        tool_queries=(query,) if query and kind not in _NO_TOOL_WORDS else (),
    )
