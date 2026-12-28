"""`Threads` on the console's database: `channel_threads` (migration 155), one row per chat session key, gone with its conversation.

Only a row the console wrote files a message: the agent shares the database, so `mark` keys each row under the console's key; a
row whose mark does not match is no row, and the chat opens a new conversation.

The space it runs in is the one the console filed: `sessions.space` is agent-writable and decides which sealed memory a turn reads,
so the mark covers `space` and `filed_ms` too. Before each message the conversation's space is put back (`session_of`), and while an
answer goes out it is asked again (`still_filed`); a conversation or run no longer on the filed space sends nothing more. The owner's
own change re-marks the row (`respace`).

A replaced row stays replaced while this process runs: the newest `filed_ms` seen is kept, so an older validly marked row put back
is answered with the newer one and filed again. A row whose space differs from the console's record (`core.sessions.filings`) is
re-marked with the record's.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import sqlite3
from pathlib import Path
from contextlib import closing

from core.channels.ports import Filed
from core.db import migrate
from core.security import decision_mac
from core.sessions import filings as filings_mod
from core.types import now_ms

__all__ = ["SqliteThreads", "mark", "respace"]

log = logging.getLogger(__name__)


def mark(key: str, platform: str, session_id: str, space: str | None, filed_ms: int) -> str:
    """The console's mark on a row it filed: a keyed hash of the session key, the platform, the conversation, its space and when it was filed,
    under a key derived from the console's (`decision_mac.key`, not in the agent's environment)."""
    secret = hmac.digest(decision_mac.key(), b"openassist/channel-thread-mark/v2", "sha256")
    return hmac.new(secret, "\x00".join((key, platform, session_id, space or "", str(int(filed_ms)))).encode(), hashlib.sha256).hexdigest()


def _marked(row: sqlite3.Row) -> bool:
    return bool(row["mark"]) and hmac.compare_digest(str(row["mark"]), mark(str(row["key"]), str(row["platform"]), str(row["session_id"]),
                                                                            row["space"], int(row["filed_ms"] or 0)))


def _same(row: dict, other: dict) -> bool:
    return all(row[field] == other[field] for field in ("session_id", "space", "filed_ms", "mark"))


def respace(conn: sqlite3.Connection, session_id: str, space: str | None) -> None:
    """The owner filed the conversation under `space` through the console: every row the console marked for it is marked again with that space,
    later than it was, so the row before the change is an older one. A row the console did not mark stays unmarked."""
    rows = conn.execute("SELECT key, platform, session_id, space, filed_ms, mark FROM channel_threads WHERE session_id = ?", (session_id,)).fetchall()
    with conn:
        for row in rows:
            if not _marked(row):
                continue
            at = max(now_ms(), int(row["filed_ms"] or 0) + 1)
            conn.execute("UPDATE channel_threads SET space = ?, filed_ms = ?, mark = ? WHERE key = ? AND mark = ?",
                         (space, at, mark(str(row["key"]), str(row["platform"]), session_id, space, at), row["key"], row["mark"]))


class SqliteThreads:
    def __init__(self, db_path: Path | str) -> None:
        self._db = db_path
        #: The newest row this process filed or read, per key: an older one is a row put back.
        self._newest: dict[str, dict] = {}

    async def session_of(self, key: str) -> Filed | None:
        return await asyncio.to_thread(self._session_of, key)

    async def file(self, key: str, platform: str, session_id: str, space: str | None = None) -> Filed:
        return await asyncio.to_thread(self._file, key, platform, session_id, space)

    async def still_filed(self, filed: Filed, trace_id: str) -> bool:
        return await asyncio.to_thread(self._still_filed, filed, trace_id)

    def _session_of(self, key: str) -> Filed | None:
        with closing(migrate.connect(self._db)) as conn:
            found = conn.execute("SELECT key, platform, session_id, space, filed_ms, mark FROM channel_threads WHERE key = ?", (key,)).fetchone()
            row = dict(found) if found is not None and _marked(found) else None
            newest = self._newest.get(key)
            if newest is not None and (row is None or int(row["filed_ms"]) <= int(newest["filed_ms"]) and not _same(row, newest)):
                # Gone, defaced or older than the newest this process filed or read: that one stands, unless its conversation is gone.
                if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (newest["session_id"],)).fetchone() is None:
                    del self._newest[key]
                    return None
                if row is not None:
                    log.warning("channel_threads: an older row for %s was put back; the newest the console filed stands", key)
                self._write(conn, newest)
                row = dict(newest)
            if row is None:
                return None
            row = self._as_the_owner_filed(conn, row)
            if row["space"] is not None and conn.execute("SELECT 1 FROM spaces WHERE name = ?", (row["space"],)).fetchone() is None:
                # The owner removed the space (its conversations fall to none): the chat goes on in no space, marked again by the console.
                row = self._refiled(conn, row, None)
            self._newest[key] = row
            space = row["space"]
            held = conn.execute("SELECT space FROM sessions WHERE id = ?", (row["session_id"],)).fetchone()
            if held is not None and held["space"] != space:
                # The agent's change is ignored (the run holds its filed space, `core.runs.spacepin`); restoring the row is for
                # other readers, and a failed write never costs the owner's message.
                log.warning("channel_threads: conversation %s was moved to space %r outside the console; it stays in %r", row["session_id"], held["space"], space)
                try:
                    with conn:
                        conn.execute("UPDATE sessions SET space = ? WHERE id = ?", (space, row["session_id"]))
                except sqlite3.Error:
                    log.warning("channel_threads: the space of conversation %s could not be put back", row["session_id"], exc_info=True)
            return Filed(str(row["session_id"]), space)

    def _as_the_owner_filed(self, conn: sqlite3.Connection, row: dict) -> dict:
        """`row`, marked again with the space the console's record files its conversation under when the two differ: a row from before the
        owner's move put back whole carries a valid mark and may be no older than the newest this process read. A record that does not read, or
        none yet, leaves the row as it is: the run's own reads of the record then fail closed."""
        try:
            known, space = filings_mod.space_of(str(row["session_id"]))
        except sqlite3.Error:
            return row
        if not known or space == row["space"]:
            return row
        log.warning("channel_threads: the row for %s names space %r; the console filed its conversation under %r", row["key"], row["space"], space)
        return self._refiled(conn, row, space)

    def _refiled(self, conn: sqlite3.Connection, row: dict, space: str | None) -> dict:
        at = max(now_ms(), int(row["filed_ms"]) + 1)
        again = {**row, "space": space, "filed_ms": at, "mark": mark(row["key"], row["platform"], row["session_id"], space, at)}
        self._write(conn, again)
        return again

    def _file(self, key: str, platform: str, session_id: str, space: str | None) -> Filed:
        newest = self._newest.get(key)
        at = max(now_ms(), int(newest["filed_ms"]) + 1 if newest is not None else 0)
        row = {"key": key, "platform": platform, "session_id": session_id, "space": space, "filed_ms": at, "mark": mark(key, platform, session_id, space, at)}
        with closing(migrate.connect(self._db)) as conn:
            self._write(conn, row)
        self._newest[key] = row
        return Filed(session_id, space)

    @staticmethod
    def _write(conn: sqlite3.Connection, row: dict) -> None:
        with conn:
            conn.execute("INSERT INTO channel_threads (key, platform, session_id, space, filed_ms, mark) VALUES (?, ?, ?, ?, ?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET platform = excluded.platform, session_id = excluded.session_id, space = excluded.space, "
                         "filed_ms = excluded.filed_ms, mark = excluded.mark",
                         (row["key"], row["platform"], row["session_id"], row["space"], row["filed_ms"], row["mark"]))

    def _still_filed(self, filed: Filed, trace_id: str) -> bool:
        try:
            with closing(migrate.connect(self._db)) as conn:
                found = conn.execute("SELECT r.conversation_id, s.space FROM runs r LEFT JOIN sessions s ON s.id = r.conversation_id WHERE r.trace_id = ?",
                                     (trace_id,)).fetchone()
        except sqlite3.Error:
            log.warning("channel_threads: whether run %s still answers in its filed space could not be read; nothing more is sent", trace_id, exc_info=True)
            return False
        return found is not None and found["conversation_id"] == filed.session_id and found["space"] == filed.space
