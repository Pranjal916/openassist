"""The owner's layout of each space, in the `space_layouts` table of `openassist.db` (migrations 132 and 145): one row per space, replaced by each change, gone
with its space. A row that no longer reads back whole is a `StoreError` and never a default layout, so a page cannot hide blocks the owner turned on."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable

from core.sessions import filings as filings_mod
from core.spaces.ports import Layout, StoreError
from core.types import now_ms

__all__ = ["SqliteLayouts"]


class SqliteLayouts:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    def all(self) -> dict[str, Layout]:
        try:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute("SELECT space, hide, title, memory_sealed FROM space_layouts").fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"the space layouts could not be read ({exc})") from None
        return {str(row[0]): _layout(str(row[0]), row[1], row[2], bool(row[3])) for row in rows}

    def of(self, space: str) -> Layout | None:
        try:
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute("SELECT space, hide, title, memory_sealed FROM space_layouts WHERE space = ?", (space,)).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"the space layout could not be read ({exc})") from None
        return None if row is None else _layout(str(row[0]), row[1], row[2], bool(row[3]))

    def keep(self, space: str, layout: Layout) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute(
                    "INSERT INTO space_layouts (space, hide, title, memory_sealed, updated_ms) VALUES (?, ?, ?, ?, ?) ON CONFLICT(space) DO UPDATE SET "
                    "hide = excluded.hide, title = excluded.title, memory_sealed = excluded.memory_sealed, updated_ms = excluded.updated_ms",
                    (space, json.dumps(list(layout.hide), separators=(",", ":")), layout.title or None, int(layout.sealed), now_ms()))
                # The seal goes in the console's own record too (`core.sessions.filings`), which the agent
                # cannot write.
                row = conn.execute("SELECT manifest FROM spaces WHERE name = ?", (space,)).fetchone()
                filings_mod.seal_space(conn, space, _area_of(row[0]) if row else "", layout.sealed)
        except sqlite3.Error as exc:
            raise StoreError(f"the space layout could not be written ({exc})") from None


def _area_of(manifest: str) -> str:
    try:
        area = json.loads(manifest)["memory"]["area"]
    except (ValueError, KeyError, TypeError):
        return ""
    return area if isinstance(area, str) else ""


def _layout(space: str, hide: str, title: str | None, sealed: bool) -> Layout:
    try:
        ids = json.loads(hide)
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ValueError("not a list of names")
    except ValueError:
        raise StoreError(f"the layout of {space} is not whole: its hidden blocks no longer read as a list") from None
    return Layout(tuple(ids), title or "", sealed)
