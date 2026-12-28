"""The inbox of a running turn: messages the owner sends while the agent works, read at the next step
boundary.

The door writes a row (`post`), the loop takes all pending rows in order (`take`) and closes the inbox when
none are left (`close`). The race is closed in the database: `post` inserts only into a `running`, unstopped,
open run and `close` stamps only with no row untaken, each one statement, so a row is read or refused (a new
run). A row left pending when the run ends is the door's (`leftovers`).

SECURITY: an inbox row is text for the model only. The agent can write this table, so the sentinel learns the
owner's words from the console's `/turns/say`, and `seen` trusts only a row whose `mark` (console key)
matches.
"""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
from dataclasses import dataclass

from core.security import decision_mac
from core.types import now_ms

__all__ = ["Steer", "Posted", "Inbox", "post", "take", "pending", "count", "close", "leftovers", "accepts", "seen", "withdraw", "mark", "POSTED", "DUPLICATE", "CLOSED"]

#: What `post` says: written, already there under this `client_msg_id`, or the run takes no messages (not
#: running, stopped or closed) and the message is a new run's.
POSTED, DUPLICATE, CLOSED = "posted", "duplicate", "closed"


@dataclass(frozen=True)
class Steer:
    id: int
    message_id: int | None
    session_id: str
    text: str
    trusted: bool = True
    trace_id: str = ""
    created_ms: int = 0


@dataclass(frozen=True)
class Posted:
    status: str
    id: int | None = None


def mark(session_id: str, client_msg_id: str, trace_id: str, message_id: int | None) -> str:
    """The console's mark on a row it wrote: a keyed hash of the conversation, client id, run and thread row,
    under a key derived from the console's (`decision_mac.key`, not in the agent's environment). SECURITY: a
    row the agent planted or moved carries no matching mark."""
    key = hmac.digest(decision_mac.key(), b"openassist/run-inbox-mark/v1", "sha256")
    said = "\x00".join((session_id, client_msg_id, trace_id, "" if message_id is None else str(int(message_id))))
    return hmac.new(key, said.encode(), hashlib.sha256).hexdigest()


def _marked(row) -> bool:
    return bool(row["mark"]) and hmac.compare_digest(str(row["mark"]), mark(row["session_id"], row["client_msg_id"], row["trace_id"], row["message_id"]))


def post(conn: sqlite3.Connection, trace_id: str, session_id: str, text: str, *, message_id: int | None = None,
         client_msg_id: str | None = None, trusted: bool = True) -> Posted:
    """Put `text` in this run's inbox, if the run takes it. One statement, so a close that lands first refuses it."""
    with conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO run_inbox (trace_id, session_id, message_id, client_msg_id, text, created_ms, trusted, mark) "
            "SELECT ?, ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM runs WHERE trace_id = ? AND status = 'running' "
            "AND inbox_closed_ms IS NULL AND cancel_requested_ms IS NULL)",
            (trace_id, session_id, message_id, client_msg_id, text, now_ms(), 1 if trusted else 0,
             mark(session_id, client_msg_id, trace_id, message_id) if client_msg_id else None, trace_id))
    if cur.rowcount:
        return Posted(POSTED, int(cur.lastrowid))
    if client_msg_id:
        seen = conn.execute("SELECT id FROM run_inbox WHERE trace_id = ? AND client_msg_id = ?",
                            (trace_id, client_msg_id)).fetchone()
        if seen is not None:
            return Posted(DUPLICATE, int(seen["id"]))
    return Posted(CLOSED)


def accepts(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Would `post` take a message for this run right now? A cheap look before the door does anything it would have to undo."""
    return conn.execute(
        "SELECT 1 FROM runs WHERE trace_id = ? AND status = 'running' AND inbox_closed_ms IS NULL "
        "AND cancel_requested_ms IS NULL", (trace_id,)).fetchone() is not None


def seen(conn: sqlite3.Connection, session_id: str, client_msg_id: str | None) -> Steer | None:
    """The row a client's message with this id already made, in any run of the conversation, so a retry finds
    it. SECURITY: only a row the console marked (`mark`); a planted or moved row is not the message."""
    if not client_msg_id:
        return None
    rows = conn.execute("SELECT id, message_id, session_id, client_msg_id, text, trusted, trace_id, created_ms, mark FROM run_inbox "
                        "WHERE session_id = ? AND client_msg_id = ? ORDER BY id DESC", (session_id, client_msg_id)).fetchall()
    row = next((r for r in rows if _marked(r)), None)
    return Steer(row["id"], row["message_id"], row["session_id"], row["text"], bool(row["trusted"]), row["trace_id"],
                 int(row["created_ms"])) if row is not None else None


def count(conn: sqlite3.Connection, trace_id: str) -> int:
    """How many messages this run has not read yet."""
    return int(conn.execute("SELECT COUNT(*) FROM run_inbox WHERE trace_id = ? AND taken_ms IS NULL", (trace_id,)).fetchone()[0])


def withdraw(conn: sqlite3.Connection, session_id: str, message_id: int) -> bool:
    """Take a message back before the run reads it. One statement against the same `taken_ms` the loop's take is, so it is either withdrawn or read, never both:
    False means the run already has it."""
    with conn:
        cur = conn.execute("DELETE FROM run_inbox WHERE session_id = ? AND message_id = ? AND taken_ms IS NULL", (session_id, message_id))
    return cur.rowcount == 1


def take(conn: sqlite3.Connection, trace_id: str) -> list[Steer]:
    """Every pending row of the run, oldest first, marked taken in the same statement: two readers cannot both have one."""
    with conn:
        rows = conn.execute(
            "UPDATE run_inbox SET taken_ms = ? WHERE trace_id = ? AND taken_ms IS NULL "
            "RETURNING id, message_id, session_id, text, trusted, trace_id", (now_ms(), trace_id)).fetchall()
    return sorted((Steer(r["id"], r["message_id"], r["session_id"], r["text"], bool(r["trusted"]), r["trace_id"]) for r in rows), key=lambda s: s.id)


def pending(conn: sqlite3.Connection, trace_id: str) -> bool:
    return conn.execute("SELECT 1 FROM run_inbox WHERE trace_id = ? AND taken_ms IS NULL LIMIT 1",
                        (trace_id,)).fetchone() is not None


def close(conn: sqlite3.Connection, trace_id: str) -> bool:
    """Stop taking messages, only if none is waiting: False means a row is untaken, and the loop reads it and asks again."""
    with conn:
        cur = conn.execute(
            "UPDATE runs SET inbox_closed_ms = ? WHERE trace_id = ? AND inbox_closed_ms IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM run_inbox WHERE trace_id = ? AND taken_ms IS NULL)",
            (now_ms(), trace_id, trace_id))
    return cur.rowcount == 1 or conn.execute(
        "SELECT inbox_closed_ms FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()["inbox_closed_ms"] is not None


def leftovers(conn: sqlite3.Connection, trace_id: str) -> list[Steer]:
    """The rows a run ended without reading, oldest first, marked taken: the door starts a new run with them. Asked only after the run's
    status has left `running`, when `post` refuses everything and so nothing can arrive between this read and the new run."""
    return take(conn, trace_id)


class Inbox:
    """The loop's view of its own run's inbox. Never raises: a database that will not answer reads as nothing waiting, so a
    steer is late rather than the run failing."""

    def __init__(self, conn: sqlite3.Connection, trace_id: str) -> None:
        self.conn, self.trace_id = conn, trace_id

    def pending(self) -> bool:
        try:
            return pending(self.conn, self.trace_id)
        except sqlite3.Error:
            return False

    def take(self) -> list[Steer]:
        try:
            return take(self.conn, self.trace_id)
        except sqlite3.Error:
            return []

    def close(self) -> bool:
        try:
            return close(self.conn, self.trace_id)
        except sqlite3.Error:
            return True
