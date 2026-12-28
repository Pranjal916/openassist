"""Topics in `openassist.db` (migration 128): `topics` and `session_topics`. Every read and write is one short transaction; a database that
cannot be read or written is a `StoreError`, never an empty list of topics."""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Sequence

from core.topics.domain.names import clean
from core.topics.domain.sorting import Group, Item
from core.topics.ports import StoreError, NameTakenError, Topic
from core.types import now_ms

__all__ = ["SqliteTopics"]

_LIVE = ("SELECT t.id, t.name, t.named_by, t.updated_ms, (SELECT COUNT(*) FROM session_topics st WHERE st.topic_id = t.id) AS n "
         "FROM topics t WHERE t.merged_into IS NULL")


def _topic(row: sqlite3.Row | tuple) -> Topic:
    return Topic(str(row[0]), str(row[1]), str(row[2]), int(row[4]), int(row[3]))


class SqliteTopics:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    @contextlib.contextmanager
    def _db(self, what: str) -> Iterator[sqlite3.Connection]:
        try:
            with contextlib.closing(self._connect()) as conn:
                yield conn
        except sqlite3.Error as exc:
            raise StoreError(f"the topics could not be {what} ({exc})") from None

    def live(self) -> tuple[Topic, ...]:
        with self._db("read") as conn:
            rows = conn.execute(f"SELECT * FROM ({_LIVE}) WHERE n > 0 ORDER BY n DESC, updated_ms DESC, id").fetchall()
        return tuple(_topic(r) for r in rows)

    def names(self) -> tuple[str, ...]:
        with self._db("read") as conn:
            rows = conn.execute("SELECT name FROM topics WHERE merged_into IS NULL ORDER BY (named_by = 'owner') DESC, updated_ms DESC").fetchall()
        return tuple(str(r[0]) for r in rows)

    def of(self, session_ids: Sequence[str]) -> dict[str, Topic]:
        if not session_ids:
            return {}
        marks = ",".join("?" * len(session_ids))
        with self._db("read") as conn:
            rows = conn.execute(
                f"SELECT st.session_id, t.id, t.name, t.named_by, t.updated_ms, "
                f"(SELECT COUNT(*) FROM session_topics x WHERE x.topic_id = t.id) FROM session_topics st JOIN topics t ON t.id = st.topic_id "
                f"WHERE t.merged_into IS NULL AND st.session_id IN ({marks})", list(session_ids)).fetchall()
        return {str(r[0]): _topic(r[1:]) for r in rows}

    def unsorted(self, limit: int) -> tuple[Item, ...]:
        with self._db("read") as conn:
            rows = conn.execute(
                "SELECT s.id, s.title, (SELECT m.content FROM messages m WHERE m.session_id = s.id AND m.role = 'assistant' AND m.kind IS NULL "
                "AND (m.status IS NULL OR m.status = 'ok') ORDER BY m.id DESC LIMIT 1) FROM sessions s "
                "WHERE s.archived = 0 AND COALESCE(s.overhead, 0) = 0 "
                "AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id AND m.role = 'user') "
                "AND NOT EXISTS (SELECT 1 FROM session_topics st WHERE st.session_id = s.id) "
                "ORDER BY s.updated_ms DESC, s.id DESC LIMIT ?", (limit,)).fetchall()
        return tuple(Item(str(r[0]), str(r[1] or ""), _last_line(r[2])) for r in rows)

    def file(self, groups: Sequence[Group], *, by: str) -> int:
        filed = 0
        with self._db("written") as conn, conn:
            for group in groups:
                topic_id = _topic_named(conn, group.name, by)
                for sid in group.session_ids:
                    done = conn.execute(
                        "INSERT OR IGNORE INTO session_topics (session_id, topic_id, filed_by, filed_ms) "
                        "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM sessions WHERE id = ?)", (sid, topic_id, by, now_ms(), sid))
                    filed += done.rowcount
                conn.execute("UPDATE topics SET updated_ms = ? WHERE id = ?", (now_ms(), topic_id))
        return filed

    def rename(self, topic_id: str, name: str) -> Topic | None:
        name = clean(name)
        if not name:
            raise ValueError("a topic needs a name")
        with self._db("written") as conn, conn:
            if _live(conn, topic_id) is None:
                return None
            other = conn.execute("SELECT id FROM topics WHERE merged_into IS NULL AND name = ? COLLATE NOCASE AND id != ?",
                                 (name, topic_id)).fetchone()
            if other:
                raise NameTakenError(str(other[0]), name)
            conn.execute("UPDATE topics SET name = ?, named_by = 'owner', updated_ms = ? WHERE id = ?", (name, now_ms(), topic_id))
            return _live(conn, topic_id)


def _live(conn: sqlite3.Connection, topic_id: str) -> Topic | None:
    row = conn.execute(f"{_LIVE} AND t.id = ?", (topic_id,)).fetchone()
    return _topic(row) if row else None


def _topic_named(conn: sqlite3.Connection, name: str, by: str) -> str:
    """The id of the live topic `name` belongs to: the live topic of that name, else the one a topic of that name was merged into, else a new
    one. A name is matched ignoring case, so a topic is never made twice for one spelling."""
    row = conn.execute("SELECT id, merged_into FROM topics WHERE name = ? COLLATE NOCASE ORDER BY (merged_into IS NULL) DESC, updated_ms DESC LIMIT 1",
                       (name,)).fetchone()
    if row:
        at = str(row[0])
        for _ in range(8):                                    # a merge keeps chains of one, but a hand-edited store must not loop
            follow = conn.execute("SELECT merged_into FROM topics WHERE id = ?", (at,)).fetchone()
            if not follow or follow[0] is None:
                return at
            at = str(follow[0])
        raise StoreError("the topics are folded into each other in a loop")
    topic_id, now = uuid.uuid4().hex, now_ms()
    conn.execute("INSERT INTO topics (id, name, named_by, created_ms, updated_ms) VALUES (?, ?, ?, ?, ?)", (topic_id, name, by, now, now))
    return topic_id


def _last_line(text: object) -> str:
    lines = [ln.strip(" \t*_`#>") for ln in str(text or "").splitlines() if ln.strip(" \t*_`#>")]
    return lines[-1][:100] if lines else ""
