"""The first-run grace (rt-31): the steps a brand-new owner walks right after choosing the password do not ask for it again.

WHO HOLDS IT: only the session `POST /api/v1/setup` minted when it made the instance's FIRST account from the page (`grant`), never a
sign-in, never a second account, never the bearer's create (it has no page to walk). One row ever (`159_first_run_grace.sql`), so
once granted it is never granted again, whatever happens to the account.

WHAT IT COVERS: only `presence.FIRST_RUN`, what the steps themselves write (the chat model, the provider or key they enrol); every
other gated act asks for the password as before.

WHEN IT ENDS, at the earliest of: `GRACE_MS` after it began, the steps finished or skipped (`setup.state` done, `end`), or that
session signing out (`end`). It is a row with an expiry, so a restart neither strands the steps nor extends it; setting `setup.state`
back to new does not reopen it. Each use is counted on the row and logged as a proof by "first run" (`account.require_presence`).
"""

from __future__ import annotations

import sqlite3

__all__ = ["GRACE_MS", "grant", "holds", "used", "end"]

#: How long the grace lasts at most: the first-run steps take a few minutes.
GRACE_MS = 30 * 60 * 1000


def grant(conn: sqlite3.Connection, sid: str, *, now_ms: int) -> bool:
    """Give the grace to `sid`, the session that just made the first account. False when it was ever granted before."""
    if not sid:
        return False
    with conn:
        made = conn.execute("INSERT OR IGNORE INTO first_run_grace (id, sid, began_ms, ends_ms) VALUES (1, ?, ?, ?)",
                            (sid, now_ms, now_ms + GRACE_MS))
    return made.rowcount == 1


def holds(conn: sqlite3.Connection, sid: str, *, now_ms: int) -> bool:
    """Does `sid` hold a grace that has not ended? False for an empty sid, and when the table cannot be read (fail closed)."""
    if not sid:
        return False
    try:
        row = conn.execute("SELECT began_ms FROM first_run_grace WHERE id = 1 AND sid = ? AND ended_ms IS NULL AND ends_ms > ?",
                           (sid, now_ms)).fetchone()
        if row is None:
            return False
        # THE STEPS' MARKER, READ ON THE ROW AND NOT ONLY ON `PUT /settings`: any write of `setup.state` since the grace began (done, or
        # done and then new again, by any writer: the CLI, a restore) ends it for good, the first time anyone looks.
        marker = conn.execute("SELECT json, updated_ms FROM settings WHERE scope = 'global' AND scope_id = '' AND key = 'setup.state'").fetchone()
    except sqlite3.Error:
        return False
    if marker is not None and (marker[0] == '"done"' or marker[1] >= row[0]):
        end(conn, now_ms=now_ms)
        return False
    return True


def used(conn: sqlite3.Connection, sid: str, what: str) -> None:
    """Count one use of the grace on its row, with what it allowed."""
    with conn:
        conn.execute("UPDATE first_run_grace SET uses = uses + 1, last_used = ? WHERE id = 1 AND sid = ?", (what[:200], sid))


def end(conn: sqlite3.Connection, *, now_ms: int, sid: str | None = None) -> None:
    """End the grace now (for `sid` only, when given). Ending it twice, or one never granted, does nothing."""
    query = "UPDATE first_run_grace SET ended_ms = ? WHERE id = 1 AND ended_ms IS NULL"
    with conn:
        conn.execute(query + (" AND sid = ?" if sid else ""), (now_ms, sid) if sid else (now_ms,))
