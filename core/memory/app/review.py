"""Demote, don't forget: a note that is due for review asks to be re-confirmed.

An area note past its `review` date, or a `fast` note whose `as_of` is older than
`caps.fast_days`, yields ONE proposal in the morning, "is <title> still true?", held in
`folder.PENDING_FILE` like every other thing curation asks the owner (`pending.hold`) and booked
as a `review-due` decision. The owner's answer is an edit: moving `as_of` forward confirms the
note, striking a line retires it. Nothing here deletes or hides a claim; a note already asked
about, its question still pending, is not asked again.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from core.memory.domain import caps as caps_mod
from core.memory.adapters import folder
from core.memory.app import pending as pending_mod
from core.memory.adapters import store

__all__ = ["REVIEW_DUE", "due", "propose"]

#: The decision a review proposal is recorded with (`memory_decisions`).
REVIEW_DUE = "review-due"


def _day(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def due(today: str) -> list[tuple[str, str]]:
    """`(path, question)` for every note due: an area note past `review`, or a `fast` note
    past `fast_days`. Oldest first, so a bounded run asks about the most overdue note."""
    now, window = _day(today), caps_mod.caps()["fast_days"]
    if now is None:
        return []
    found: list[tuple[date, str, str]] = []
    for note in store.walk():
        confirmed, review = _day(note.as_of), _day(note.review)
        past_review = review is not None and review < now and note.path.startswith(
            f"{folder.AREAS_DIR}/")
        past_fast = (note.volatility == "fast" and confirmed is not None
                     and confirmed < now - timedelta(days=window))
        if past_review or past_fast:
            since = note.as_of.strip()[:10] or "never"
            found.append((review if past_review else confirmed, note.path,
                          f"Is {note.title or note.path} still true? Last confirmed {since}."))
    return [(path, question) for _, path, question in sorted(found)]


def propose(conn: sqlite3.Connection, *, trace_id: str, day: str) -> list[dict]:
    """Hold one proposal per due note, at most `facts_per_day` a run, and return the
    `review-due` decisions to record. A question already pending is not held twice."""
    # Only a LIVE line counts as pending: a struck (judged) question may be asked again.
    pending = {c.text for c in folder.claims(folder.PENDING_FILE) if not c.struck}
    decisions: list[dict] = []
    fresh = [(path, question) for path, question in due(folder.today())
             if f"{REVIEW_DUE}: {question}" not in pending]
    for path, question in fresh[:caps_mod.caps()["facts_per_day"]]:
        if pending_mod.hold(conn, kind=REVIEW_DUE, claim=question, day=day, source_path=path,
                            trace_id=trace_id):
            decisions.append({"claim": question, "decision": REVIEW_DUE, "audit_id": ""})
    return decisions
