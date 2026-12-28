"""The two sources that are a human's own decision to make: approvals and proposals."""

from __future__ import annotations

import sqlite3

from core.types import now_ms

from .model import Item, Next, _title

__all__: list[str] = []


def _approvals(conn: sqlite3.Connection) -> list[Item]:
    """The feed card and the queue card render the SAME pause — the whole point of the
    shared component this row now feeds. Every contract field `pending_approvals()`
    composes (`sentence`, `sentence_source`, `risk`, `input_digest`, `preview`,
    `requested_at`) is forwarded VERBATIM.

    THIS USED TO PARSE `title`. The card was built from a synthesized "{tool} is paused
    for your decision" string and `detail` fell back to the raw `reason` column when the
    gateway wrote no plain sentence — so the feed told the owner "the gateway recorded no
    arguments" over a live approve button, on a row where the gateway HAD recorded them and
    the queue right next to it said so. `detail` stays as the plain-language fallback for a
    reader that has not shipped the sentence-aware card yet; `sentence` is the one an
    updated card actually leads with, same as the queue.
    """
    from core.security.approvals import pending_approvals

    out = []
    for row in pending_approvals(conn):
        tool = row.get("tool") or "a tool"
        out.append(Item(
            kind="approval", id=f"approval:{row['id']}", state="waiting",
            title=_title(f"{tool} is paused for your decision"),
            # The plain sentence, never the raw rule id: when the gateway wrote
            # no reason, the code used to leak here — the one place on Home it could.
            detail=(row.get("plain") or row.get("reason") or ""),
            ns=row.get("ns"), trace_id=row.get("trace_id"),
            since_ms=int(row.get("requested_at") or now_ms()),
            href=f"/approvals/{row['id']}",
            next=Next(label="Review and decide", href=f"/approvals/{row['id']}"),
            sentence=row.get("sentence"),
            sentence_source=row.get("sentence_source"),
            risk=row.get("risk"),
            input_digest=row.get("input_digest"),
            preview=row.get("preview"),
            requested_at=row.get("requested_at"),
            tool=row.get("tool"),
        ))
    return out


def _proposals(conn: sqlite3.Connection) -> list[Item]:
    """Pending decisions, and — the one this module was written for — accepted decisions
    that were never carried out."""
    from core.proposals.proposals import APPLIABLE_KINDS

    # Advisory kinds are deliberately excluded from the unapplied half. A curator finding
    # ends at the decision; keeping it here would put an "Apply it" button on it that can
    # only ever 400, and a button that cannot work teaches you to distrust the ones that
    # can.
    placeholders = ",".join("?" * len(APPLIABLE_KINDS))
    rows = conn.execute(
        "SELECT id, created_ms, decided_ms, job, kind, title, status, next_step, trace_id "
        "FROM proposals WHERE status = 'pending' "
        f"   OR (status = 'accepted' AND applied_ms IS NULL AND kind IN ({placeholders})) "
        "ORDER BY created_ms DESC, id DESC LIMIT 50",
        tuple(sorted(APPLIABLE_KINDS)),
    ).fetchall()

    out = []
    for row in rows:
        unapplied = row["status"] == "accepted"
        # A pending proposal is decided on Today's "New skills to review" (`GET /proposals`, accept and dismiss); a row that is only accepted has its Apply below.
        if unapplied:
            # Endpoint paths are UNPREFIXED: the browser client's api() owns the
            # /api/v1 base and prepends it to everything it is handed. This field
            # shipped prefixed for three releases, so every Apply tap on the Home card
            # POSTed /api/v1/api/v1/... and rendered the routing 404's literal
            # "Not Found" under the card — while the very same proposal applied
            # fine from the Automation page, which builds its own path.
            step = Next(label=row["next_step"] or "Apply it",
                        method="POST", endpoint=f"/proposals/{row['id']}/apply")
            detail = ("You accepted this. It has not been carried out yet — deciding and "
                      "applying are separate acts, and this is the second one.")
        else:
            step = Next(label="Review it", href="/today#new-skills")
            detail = f"raised by {row['job']}"
        out.append(Item(
            kind="proposal", id=f"proposal:{row['id']}",
            state="unapplied" if unapplied else "proposed",
            title=_title(row["title"]), detail=detail,
            trace_id=row["trace_id"], href=None if unapplied else "/today#new-skills",
            since_ms=int((row["decided_ms"] if unapplied else row["created_ms"]) or now_ms()),
            next=step,
            # The quieter exit, on every proposal row. Two stale rows sat here for days
            # with Apply as their only verb — Apply refused them (correctly), and the
            # queue became a standing accusation with no way to answer it.
            secondary=Next(label="Dismiss", method="POST",
                           endpoint=f"/proposals/{row['id']}/dismiss"),
        ))
    return out
