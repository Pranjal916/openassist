"""The spaces asked for from a template and not yet accepted, in the `space_drafts` table of `openassist.db` (migration 132): one row per name, kept
until its card is taken and aged out after a day, so a month of use leaves none."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable

from core.spaces.ports import Draft, StoreError

__all__ = ["SqliteDrafts"]


class SqliteDrafts:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    def live(self, since_ms: int) -> tuple[Draft, ...]:
        try:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute("SELECT name, template, title, created_ms FROM space_drafts WHERE created_ms >= ? ORDER BY created_ms, name", (since_ms,)).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"the space drafts could not be read ({exc})") from None
        return tuple(Draft(str(r[0]), str(r[1]), str(r[2]), int(r[3])) for r in rows)

    def keep(self, draft: Draft) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("INSERT INTO space_drafts (name, template, title, created_ms) VALUES (?, ?, ?, ?)",
                             (draft.name, draft.template, draft.title, draft.at_ms))
        except sqlite3.Error as exc:
            raise StoreError(f"the space draft could not be written ({exc})") from None

    def drop(self, name: str) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM space_drafts WHERE name = ?", (name,))
        except sqlite3.Error as exc:
            raise StoreError(f"the space draft could not be removed ({exc})") from None

    def purge(self, before_ms: int) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM space_drafts WHERE created_ms < ?", (before_ms,))
        except sqlite3.Error as exc:
            raise StoreError(f"the old space drafts could not be removed ({exc})") from None
