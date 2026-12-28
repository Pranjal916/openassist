"""Working preferences: the owner's corrections become proposals they can accept into `PERSONA.md`.

This reads the same transcript extraction does for the moments the owner said how they want work done.
The model returns `{rule, quote, message}` (`proposal.check("prefs")`), and an item is kept only when:

- its message is a receipted `user` row (the owner's accept on the card is the wall);
- the conversation read nothing from outside, since a page could plant a "correction";
- the quote is in the message (`grounded`), the rule says what it says (`faithful`), neither is secret-shaped;
- `PERSONA.md` does not already say it.

A kept item is a `preference` proposal, never a write: `PERSONA.md` rides every turn in the trusted
prefix. At most `agent.preference_weekly_cap` a week, and a rule once proposed is never raised again.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from core.memory import ports
from core.memory.app import curate as curate_mod
from core.memory.app import extract as extract_mod
from core.memory.app import proposal
from core.memory.domain import claimtext
from core.proposals import proposals as proposals_mod
from core.security import rails as rails_mod
from core.types import now_ms

__all__ = ["KIND", "JOB", "PROPOSED", "NOT_OWNER", "MAX_ITEMS", "Found", "propose", "weekly_cap"]

#: The proposal kind, and the job it is filed under (the nightly curation and the flush both run as it).
KIND = "preference"
JOB = "curate"
#: The decision a filed proposal is booked with (`memory_decisions`).
PROPOSED = "preference-proposed"
#: An item whose message is not the owner's receipted words, or whose conversation read outside text.
NOT_OWNER = "dropped-not-owner"
#: The most items one ask returns; past it an item is never attempted.
MAX_ITEMS = 3
#: The words a card's title leads with (`core.proposals.inbox`).
TITLE_PREFIX = "How to work with me: "
_WEEK_MS = 7 * 86_400_000
_WS = re.compile(r"\s+")


@dataclass
class Found:
    """What one preference pass did: the decisions to record and why it stopped, if it did."""

    proposed: list[str] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)
    why: str = ""
    failed: str = ""


def weekly_cap() -> int:
    """`agent.preference_weekly_cap`, or `PolicyKeyError`."""
    return rails_mod.agent_required_positive_int("preference_weekly_cap")


def _listing(messages: list[dict]) -> str:
    """The numbered transcript, each line naming who spoke, cut where extraction cuts."""
    who = {"user": "owner", "assistant": "assistant"}
    listing = "\n".join(f"M{i} ({who.get(m['role'], m['role'])}): {m['content']}"
                        for i, m in enumerate(messages, start=1))
    return extract_mod.cut_listing(listing)


def _raised_this_week(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM proposals WHERE kind = ? AND created_ms >= ?",
                            (KIND, now_ms() - _WEEK_MS)).fetchone()[0])


def _ever_raised(conn: sqlite3.Connection, fingerprint: str) -> bool:
    return conn.execute("SELECT 1 FROM proposals WHERE kind = ? AND fingerprint = ?",
                        (KIND, fingerprint)).fetchone() is not None


def _fingerprint(rule: str) -> str:
    return proposals_mod.fingerprint_of(KIND, " ".join(sorted(claimtext.words(rule))))


def _body(rule: str, quote: str, day: str) -> str:
    return (f"You said, on {day}:\n\n> {quote}\n\nAccepting adds this line under `## How to work with me` in "
            f"`PERSONA.md`, which the assistant reads at the start of every conversation:\n\n- {rule}\n")


def _judge(item: dict, origin: dict | None, *, tainted: Callable[[str], bool], persona: str) -> str:
    """The decision for one item before it is filed: "" when it may be proposed."""
    rule, quote = item["rule"], item["quote"]
    if curate_mod.is_sensitive(rule) or curate_mod.is_sensitive(quote):
        return "dropped-sensitive"
    if origin is None or origin.get("role") != "user" or not origin.get("receipt") \
            or tainted(str(origin.get("session_id") or "")):
        return NOT_OWNER
    if not rule or not claimtext.grounded(quote, str(origin.get("content") or "")) \
            or not claimtext.faithful(rule, quote):
        return "dropped-ungrounded"
    if any(claimtext.containment(rule, line) >= curate_mod.ECHO_AT for line in persona.splitlines() if line.strip()):
        return "echo"
    return ""


def propose(conn: sqlite3.Connection, *, day: str, trace_id: str, asker: ports.Asker | None,
            tainted: Callable[[str], bool], persona: str, session_id: str = "",
            since_ms: int = 0) -> Found:
    """File the day's (or one conversation's) preferences that pass as proposals. `asker` None asks nothing."""
    found = Found()
    # A conversation that read outside text is not shown: a page could steer which message the model picks.
    seen: dict[str, bool] = {}
    messages = [m for m in extract_mod.transcript(conn, day=day, session_id=session_id, since_ms=since_ms)
                if not seen.setdefault(str(m.get("session_id") or ""), tainted(str(m.get("session_id") or "")))]
    # Nothing to read: no receipted owner message in a clean conversation.
    if not any(m["role"] == "user" and m.get("receipt") for m in messages):
        found.why = "no preference to look for: nothing you said"
        return found
    if asker is None:
        found.why = extract_mod.NO_MODEL
        return found
    system, refused = curate_mod.recipe("prefs")
    if refused:
        found.why = refused
        return found
    plan, failure = asker.ask("prefs", system.replace("{max_items}", str(MAX_ITEMS)), _listing(messages))
    items = curate_mod.usable_list(plan.get("preferences")) if plan is not None else None
    if failure or items is None:
        found.why = found.failed = failure or proposal.UNUSABLE["prefs"]
        return found
    by_message = {f"M{i}": m for i, m in enumerate(messages, start=1)}
    room = max(0, weekly_cap() - _raised_this_week(conn))
    for raw in items[:MAX_ITEMS]:
        item = raw if isinstance(raw, dict) else {}
        rule = _WS.sub(" ", str(item.get("rule") or "")).strip()
        quote = str(item.get("quote") or "")
        decision = _judge({"rule": rule, "quote": quote}, by_message.get(str(item.get("message") or "")),
                          tainted=tainted, persona=persona)
        fingerprint = _fingerprint(rule)
        if not decision and _ever_raised(conn, fingerprint):
            decision = "echo"
        if not decision and room <= 0:
            decision = "dropped-beyond-cap"
        shown = curate_mod.SENSITIVE_PLACEHOLDER if decision == "dropped-sensitive" else rule
        if decision:
            found.decisions.append({"claim": shown, "decision": decision, "audit_id": ""})
            continue
        origin = by_message[str(item.get("message"))]
        proposals_mod.propose(
            conn, job=JOB, kind=KIND, title=f"{TITLE_PREFIX}{rule}", body=_body(rule, quote, day),
            trace_id=trace_id, fingerprint=fingerprint,
            payload={"rule": rule, "quote": quote, "message_id": int(origin["id"]),
                     "session_id": str(origin.get("session_id") or "")})
        room -= 1
        found.proposed.append(rule)
        found.decisions.append({"claim": rule, "decision": PROPOSED, "audit_id": ""})
    return found
