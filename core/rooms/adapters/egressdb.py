"""The egress log in the broker's `rooms.db`: what crossed each room's smokescreen, and the calls run in each room.

`egress` has a row per connection (`conn`) or unseen stretch (`gap`), keyed by the proxy's connection id so
repeats merge. `room_calls` rows open at a call's start, so a mid-call death leaves the window. Attribution to a
call is at query time by window; between calls is none, and the row is the trace's that held the room when it opened
(`room_traces`, a kept room's tenures). At most `ROW_CAP` rows per room, then one `gap`.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Any

from core.rooms.domain.crossing import Call, Close, Crossing, Crossings, Decision, Watched

__all__ = ["CALLS", "EGRESS", "INDEXES", "ROW_CAP", "TRACES", "SqliteEgress"]

ROW_CAP = 2000
ROOMS_LISTED = 50
#: A call that never returned (the broker died) is open until its room stops.
NEVER = 1 << 62
EGRESS = """CREATE TABLE IF NOT EXISTS egress (
    room TEXT NOT NULL, conn_id TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'conn', host TEXT NOT NULL DEFAULT '', allow INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '', opened_ms INTEGER NOT NULL, closed_ms INTEGER, bytes_in INTEGER, bytes_out INTEGER,
    error TEXT NOT NULL DEFAULT '', PRIMARY KEY (room, conn_id))"""
CALLS = ("CREATE TABLE IF NOT EXISTS room_calls (room TEXT NOT NULL, trace TEXT NOT NULL, span TEXT NOT NULL, tool TEXT NOT NULL, "
         "started_ms INTEGER NOT NULL, ended_ms INTEGER)")
#: Each turn's tenure of a kept room: the trace that holds it from `from_ms` (a join, `SqliteJournal.retraced`; the first holder from 0).
TRACES = "CREATE TABLE IF NOT EXISTS room_traces (room TEXT NOT NULL, trace TEXT NOT NULL, from_ms INTEGER NOT NULL)"
INDEXES = ("CREATE INDEX IF NOT EXISTS room_calls_in_room ON room_calls (room, started_ms)",
           "CREATE INDEX IF NOT EXISTS room_traces_in_room ON room_traces (room, from_ms)",
           "CREATE INDEX IF NOT EXISTS egress_opened ON egress (opened_ms)",
           "CREATE INDEX IF NOT EXISTS rooms_by_trace ON rooms (trace)", "CREATE INDEX IF NOT EXISTS room_calls_by_trace ON room_calls (trace)")
COLUMNS = "room, conn_id, host, allow, reason, opened_ms, closed_ms, bytes_in, bytes_out, error"
#: A decision fills what the close line has not, and never takes back what it has.
DECIDED = f"""INSERT INTO egress ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT (room, conn_id) DO UPDATE SET host = excluded.host, allow = excluded.allow, reason = excluded.reason,
    opened_ms = excluded.opened_ms, closed_ms = COALESCE(egress.closed_ms, excluded.closed_ms),
    bytes_in = COALESCE(egress.bytes_in, excluded.bytes_in), bytes_out = COALESCE(egress.bytes_out, excluded.bytes_out),
    error = CASE WHEN egress.error = '' THEN excluded.error ELSE egress.error END"""
#: A close is the last word: it overwrites the stop's guess at when the tunnel ended, and the bytes it did not know.
CLOSED = f"""INSERT INTO egress ({COLUMNS}) VALUES (?, ?, ?, 1, '', ?, ?, ?, ?, ?)
    ON CONFLICT (room, conn_id) DO UPDATE SET closed_ms = excluded.closed_ms, bytes_in = excluded.bytes_in,
    bytes_out = excluded.bytes_out, error = excluded.error"""
#: A connection belongs to the latest-begun call whose window holds its opening (`SEEN`: one trace's rooms;
#: `WINDOW`: every room from a time, each row on its own call's trace).
JOINED = """SELECT e.room, e.conn_id, e.kind, e.host, e.allow, e.reason, e.opened_ms, e.closed_ms, e.bytes_in, e.bytes_out, e.error,
    c.span, c.tool, c.started_ms, c.ended_ms, c.trace
    FROM rooms r JOIN egress e ON e.room = r.room
    LEFT JOIN room_calls c ON c.rowid = (SELECT w.rowid FROM room_calls w WHERE w.room = e.room AND e.kind = 'conn' AND e.opened_ms >= w.started_ms
        AND e.opened_ms < COALESCE(w.ended_ms, r.stopped * 1000, ?) ORDER BY w.started_ms DESC, w.rowid DESC LIMIT 1)"""
#: A trace's rooms: those it started or holds now (a kept room's join moves `trace`), held once, and called in. A row is on its call's trace, else on the
#: trace that held the room when it opened (a later join never moves a past turn's rows), else the room's.
_OF_TRACE = ("(r.trace = ? OR r.room IN (SELECT room FROM room_calls WHERE trace = ?) "
             "OR r.room IN (SELECT room FROM room_traces WHERE trace = ?))")
_HELD = ("COALESCE(c.trace, (SELECT t.trace FROM room_traces t WHERE t.room = e.room AND t.from_ms <= e.opened_ms "
         "ORDER BY t.from_ms DESC, t.rowid DESC LIMIT 1), r.trace)")
SEEN = f"{JOINED} WHERE {_OF_TRACE} AND r.plugin != '' AND {_HELD} = ? ORDER BY e.opened_ms, e.conn_id LIMIT ?"
#: The NEWEST rows when the window is cut: a page draws what is happening now.
WINDOW = f"{JOINED} WHERE e.opened_ms >= ? AND r.plugin != '' ORDER BY e.opened_ms DESC, e.conn_id DESC LIMIT ?"
LISTED = """SELECT r.room, r.plugin, r.unreadable, EXISTS (SELECT 1 FROM egress g WHERE g.room = r.room AND g.kind = 'gap')
    FROM rooms r WHERE r.plugin != '' AND """
ROOMS = f"{LISTED}{_OF_TRACE} ORDER BY r.started LIMIT ?"
#: The rooms that were up at some point of the window: not stopped, or stopped inside it. The newest `ROOMS_LISTED`.
ROOMS_UP = f"{LISTED}(r.stopped IS NULL OR r.stopped * 1000 >= ?) ORDER BY r.started DESC LIMIT ?"


def _crossing(row: tuple[Any, ...]) -> Crossing:
    room, conn, kind, host, allow, reason, opened, closed, bytes_in, bytes_out, error, span, tool, started, ended, trace = row
    return Crossing(room, conn, kind, host, bool(allow), reason, opened, closed, bytes_in, bytes_out, error,
                    None if span is None else Call(span, tool, started, ended, trace))


class SqliteEgress:
    """Rooms' connections and calls in the journal's file: the follower writes egress, the broker `called`/`returned`, the
    console reads `crossings`."""

    def __init__(self, db: sqlite3.Connection, lock: threading.Lock) -> None:
        self._db, self._lock = db, lock

    def crossed(self, room: str, seen: Decision | Close) -> None:
        """One line of the proxy's log, in whichever order the lines came: a decision and its close make one row, and a line read twice changes nothing."""
        with self._lock:
            if self._db.execute("SELECT 1 FROM egress WHERE room = ? AND conn_id = ?", (room, seen.conn)).fetchone() is None and self._full(room):
                self._gap(room, seen.opened_ms, "row_cap")
            elif isinstance(seen, Decision):
                self._db.execute(DECIDED, (room, seen.conn, seen.host, int(seen.allow), seen.reason, seen.opened_ms, seen.closed_ms, seen.bytes_in,
                                           seen.bytes_out, seen.error))
            else:
                self._db.execute(CLOSED, (room, seen.conn, seen.host, seen.opened_ms, seen.closed_ms, seen.bytes_in, seen.bytes_out, seen.error))

    def _full(self, room: str) -> bool:
        (held,) = self._db.execute("SELECT COUNT(*) FROM egress WHERE room = ? AND kind = 'conn'", (room,)).fetchone()
        return bool(held >= ROW_CAP)

    def unreadable(self, room: str, at_ms: int) -> None:
        """The count is for the owner to read; the gap is for the record to be true: a request can make smokescreen write a line no reader can take."""
        with self._lock:
            self._db.execute("UPDATE rooms SET unreadable = unreadable + 1 WHERE room = ?", (room,))
            self._gap(room, at_ms, "unreadable")

    def gap(self, room: str, at_ms: int, why: str) -> None:
        """The broker could not see the proxy from `at_ms` (once for each `why`): what crossed after it is unwitnessed."""
        with self._lock:
            self._gap(room, at_ms, why)

    def _gap(self, room: str, at_ms: int, why: str) -> None:
        self._db.execute("INSERT OR IGNORE INTO egress (room, conn_id, kind, reason, opened_ms) VALUES (?, ?, 'gap', ?, ?)", (room, f"gap:{why}", why, at_ms))

    def drained(self, room: str, at_ms: int) -> None:
        """The proxy is stopped and its log read to the end: a tunnel with no close line is closed at `at_ms`, its bytes unknown."""
        with self._lock:
            self._db.execute("UPDATE egress SET closed_ms = ? WHERE room = ? AND kind = 'conn' AND closed_ms IS NULL", (at_ms, room))

    def called(self, room: str, trace: str, span: str, tool: str, started_ms: int) -> int:
        """A call's window opens, on the ticket's trace and span. The return is the window's handle."""
        with self._lock:
            made = self._db.execute("INSERT INTO room_calls (room, trace, span, tool, started_ms) VALUES (?, ?, ?, ?, ?)", (room, trace, span, tool, started_ms))
        return int(made.lastrowid or 0)

    def retraced(self, room: str, trace: str, at_ms: int) -> None:
        """A kept room's join: `trace` holds it from `at_ms`; the trace it held before keeps what opened earlier (its first tenure is recorded on the
        first join). Called under the journal's lock."""
        self._db.execute("INSERT INTO room_traces (room, trace, from_ms) SELECT room, trace, 0 FROM rooms WHERE room = ? "
                         "AND NOT EXISTS (SELECT 1 FROM room_traces WHERE room = ?)", (room, room))
        self._db.execute("INSERT INTO room_traces (room, trace, from_ms) VALUES (?, ?, ?)", (room, trace, at_ms))

    def returned(self, call: int, ended_ms: int) -> None:
        with self._lock:
            self._db.execute("UPDATE room_calls SET ended_ms = ? WHERE rowid = ?", (ended_ms, call))

    def crossings(self, trace: str, limit: int) -> Crossings:
        """The plugin rooms of `trace` (`_OF_TRACE`), and at most `limit` rows of what crossed in them on it, each with the call whose window held its opening."""
        with self._lock:
            rooms = self._db.execute(ROOMS, (trace, trace, trace, ROOMS_LISTED)).fetchall()
            rows = self._db.execute(SEEN, (NEVER, trace, trace, trace, trace, limit + 1)).fetchall()
        return Crossings(tuple(Watched(room, plugin, lost, bool(gap)) for room, plugin, lost, gap in rooms),
                         tuple(_crossing(row) for row in rows[:limit]), len(rows) > limit)

    def window(self, since_ms: int, limit: int) -> Crossings:
        """The plugin rooms that were up since `since_ms` and at most `limit` of what opened in them since, oldest first, each with its call and that call's own trace."""
        with self._lock:
            rooms = self._db.execute(ROOMS_UP, (since_ms, ROOMS_LISTED)).fetchall()
            rows = self._db.execute(WINDOW, (NEVER, since_ms, limit + 1)).fetchall()
        return Crossings(tuple(Watched(room, plugin, lost, bool(gap)) for room, plugin, lost, gap in reversed(rooms)),
                         tuple(_crossing(row) for row in reversed(rows[:limit])), len(rows) > limit)

    def prune(self, before_ms: int) -> None:
        """Forget what opened before: a room that stopped before the cutoff has nothing newer."""
        with self._lock:
            self._db.execute("DELETE FROM egress WHERE opened_ms < ?", (before_ms,))
            self._db.execute("DELETE FROM room_calls WHERE started_ms < ?", (before_ms,))
            self._db.execute("DELETE FROM room_traces WHERE room NOT IN (SELECT room FROM rooms)")
