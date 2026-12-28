"""Goals and ideas in `openassist.db` (migration 129): `goals`, `goal_sessions` and `ideas`. Each call is one short transaction; a database that
cannot be read or written is a `StoreError`, never an empty strip. The `href` column of `ideas` is checked by the database to be an address inside
the app."""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from core.jobs.goals.ideas import Idea
from core.jobs.goals.titles import GOAL_CHARS, clean
from core.types import now_ms

__all__ = ["Goal", "IdeaRow", "SqliteGoals", "SqliteIdeas", "StoreError"]


class StoreError(RuntimeError):
    """The store exists and cannot be read or written. Never an empty strip: goals that cannot be read are not 'no goals'."""


@dataclass(frozen=True)
class Goal:
    """An open goal: its title, how many conversations work toward it, when one of them (or the goal) last changed, and the conversation to open
    for it (the one most recently worked in)."""

    id: str
    title: str
    chats: int
    worked_ms: int
    session_id: str | None


@dataclass(frozen=True)
class IdeaRow:
    id: str
    title: str
    why: str
    href: str
    made_ms: int


class _Table:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    _NAME = ""

    @contextlib.contextmanager
    def _db(self, what: str) -> Iterator[sqlite3.Connection]:
        try:
            with contextlib.closing(self._connect()) as conn:
                yield conn
        except sqlite3.Error as exc:
            raise StoreError(f"the {self._NAME} could not be {what} ({exc})") from None


# `worked_ms` is the newest of the goal's own change and its conversations'; `session_id` the conversation worked in last.
_OPEN = (
    "SELECT g.id, g.title, (SELECT COUNT(*) FROM goal_sessions gs WHERE gs.goal_id = g.id), "
    "MAX(g.updated_ms, COALESCE((SELECT MAX(s.updated_ms) FROM goal_sessions gs JOIN sessions s ON s.id = gs.session_id "
    "WHERE gs.goal_id = g.id), 0)), "
    "(SELECT s.id FROM goal_sessions gs JOIN sessions s ON s.id = gs.session_id WHERE gs.goal_id = g.id "
    "ORDER BY s.updated_ms DESC, s.id DESC LIMIT 1) "
    "FROM goals g WHERE g.done_ms IS NULL AND g.dropped_ms IS NULL")


def _goal(row: Sequence[Any]) -> Goal:
    return Goal(str(row[0]), str(row[1]), int(row[2]), int(row[3]), None if row[4] is None else str(row[4]))


class SqliteGoals(_Table):
    _NAME = "goals"

    def create(self, title: str, session_id: str | None) -> Goal:
        title = clean(title, GOAL_CHARS)
        if not title:
            raise ValueError("a goal needs a title")
        goal_id, now = uuid.uuid4().hex, now_ms()
        with self._db("written") as conn, conn:
            if session_id is not None and conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
                raise LookupError(session_id)
            conn.execute("INSERT INTO goals (id, title, created_ms, updated_ms) VALUES (?, ?, ?, ?)", (goal_id, title, now, now))
            if session_id is not None:
                conn.execute("INSERT INTO goal_sessions (goal_id, session_id, linked_ms) VALUES (?, ?, ?)", (goal_id, session_id, now))
            made = conn.execute(f"{_OPEN} AND g.id = ?", (goal_id,)).fetchone()
        return _goal(made)

    def open(self) -> tuple[Goal, ...]:
        with self._db("read") as conn:
            rows = conn.execute(f"SELECT * FROM ({_OPEN}) ORDER BY 4 DESC, 1").fetchall()
        return tuple(_goal(r) for r in rows)

    def of_session(self, session_id: str) -> Goal | None:
        with self._db("read") as conn:
            row = conn.execute(
                f"{_OPEN} AND g.id = (SELECT gs.goal_id FROM goal_sessions gs JOIN goals x ON x.id = gs.goal_id WHERE gs.session_id = ? "
                "AND x.done_ms IS NULL AND x.dropped_ms IS NULL ORDER BY gs.linked_ms DESC LIMIT 1)", (session_id,)).fetchone()
        return _goal(row) if row else None

    def link(self, goal_id: str, session_id: str) -> Goal | None:
        with self._db("written") as conn, conn:
            if conn.execute(f"{_OPEN} AND g.id = ?", (goal_id,)).fetchone() is None:
                return None
            if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is None:
                raise LookupError(session_id)
            conn.execute("INSERT OR IGNORE INTO goal_sessions (goal_id, session_id, linked_ms) VALUES (?, ?, ?)", (goal_id, session_id, now_ms()))
            conn.execute("UPDATE goals SET updated_ms = ? WHERE id = ?", (now_ms(), goal_id))
            return _goal(conn.execute(f"{_OPEN} AND g.id = ?", (goal_id,)).fetchone())

    def finish(self, goal_id: str, how: str) -> bool:
        if how not in ("done", "dropped"):
            raise ValueError("a goal is finished as done or dropped")
        column = "done_ms" if how == "done" else "dropped_ms"
        with self._db("written") as conn, conn:
            return conn.execute(f"UPDATE goals SET {column} = ?, updated_ms = ? WHERE id = ? AND done_ms IS NULL AND dropped_ms IS NULL",
                                (now_ms(), now_ms(), goal_id)).rowcount > 0


class SqliteIdeas(_Table):
    _NAME = "ideas"

    def open(self) -> tuple[IdeaRow, ...]:
        with self._db("read") as conn:
            rows = conn.execute("SELECT id, title, why, href, made_ms FROM ideas WHERE dismissed_ms IS NULL ORDER BY made_ms DESC, id").fetchall()
        return tuple(IdeaRow(str(r[0]), str(r[1]), str(r[2]), str(r[3]), int(r[4])) for r in rows)

    def add(self, ideas: Sequence[Idea]) -> int:
        with self._db("written") as conn, conn:
            for idea in ideas:
                conn.execute("INSERT INTO ideas (id, title, why, href, made_ms) VALUES (?, ?, ?, ?, ?)",
                             (uuid.uuid4().hex, idea.title, idea.why, idea.href, now_ms()))
        return len(ideas)

    def expire(self, before_ms: int) -> int:
        with self._db("written") as conn, conn:
            return conn.execute("UPDATE ideas SET dismissed_ms = ? WHERE dismissed_ms IS NULL AND made_ms < ?", (now_ms(), before_ms)).rowcount
