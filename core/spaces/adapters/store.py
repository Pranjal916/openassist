"""The installed spaces, in the `spaces` table (migration 121): the manifest in canonical spelling, read
through the same closed parse, so a row the parser refuses is a `StoreError`.

Watch results (124) are deleted on removal and on reinstall (a rule id may name a new tool). A removed space's
area stays with its chats (`removed_space_chats`, 151), sealed if its layout sealed it (`area_seals`, 148)."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable

from core.sessions import filings as filings_mod
from core.spaces.domain.manifest import Space, parse
from core.spaces.ports import Installed, StoreError
from core.types import now_ms

__all__ = ["SqliteSpaces"]


class SqliteSpaces:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    def installed(self) -> tuple[Installed, ...]:
        try:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute("SELECT name, manifest, source, installed_at FROM spaces ORDER BY installed_at, name").fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"the spaces could not be read ({exc})") from None
        return tuple(Installed(_space(row[0], row[1]), str(row[2]), int(row[3])) for row in rows)

    def one(self, name: str) -> Installed | None:
        try:
            with contextlib.closing(self._connect()) as conn:
                row = conn.execute("SELECT name, manifest, source, installed_at FROM spaces WHERE name = ?", (name,)).fetchone()
        except sqlite3.Error as exc:
            raise StoreError(f"the space could not be read ({exc})") from None
        return None if row is None else Installed(_space(row[0], row[1]), str(row[2]), int(row[3]))

    def save(self, space: Space, source: str) -> None:
        manifest = json.dumps(space.to_dict(), sort_keys=True, separators=(",", ":"))
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM space_watch_results WHERE space = ?", (space.name,))
                conn.execute(
                    "INSERT INTO spaces (name, manifest, source, installed_at) VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                    "manifest = excluded.manifest, source = excluded.source, installed_at = excluded.installed_at",
                    (space.name, manifest, source, now_ms()))
                # A seal the owner's layout holds in the console's record follows the manifest's area (`core.sessions.filings`).
                filings_mod.follow_area(conn, space.name, space.area)
        except sqlite3.Error as exc:
            raise StoreError(f"the space could not be written ({exc})") from None

    def rearrange(self, space: Space) -> bool:
        manifest = json.dumps(space.to_dict(), sort_keys=True, separators=(",", ":"))
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                done = conn.execute("UPDATE spaces SET manifest = ? WHERE name = ?", (manifest, space.name)).rowcount > 0
                if done:
                    filings_mod.follow_area(conn, space.name, space.area)
                    # A result belongs to a rule; the rules this space still has keep theirs.
                    kept = [w.id for w in space.watch]
                    conn.execute(f"DELETE FROM space_watch_results WHERE space = ? AND rule NOT IN ({','.join('?' * len(kept))})", (space.name, *kept))
                return done
        except sqlite3.Error as exc:
            raise StoreError(f"the space could not be written ({exc})") from None

    def remove(self, name: str) -> bool:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                row = conn.execute("SELECT manifest FROM spaces WHERE name = ?", (name,)).fetchone()
                if row is not None:
                    area = _space(name, row[0]).area.casefold()
                    # Its chats' `space` goes NULL with the row (migration 126): the area they were filed under is kept, in the same transaction, so a seal still reaches them.
                    conn.execute("INSERT OR REPLACE INTO removed_space_chats (session_id, area, removed_ms) SELECT id, ?, ? FROM sessions WHERE space = ?", (area, now_ms(), name))
                    # The layout's seal goes with the space (132), so it is copied to `area_seals` in this
                    # transaction. Stamped 0 when another space names the area (`spacescope.owners`); the
                    # earlier time wins.
                    stamp = 0 if _named_elsewhere(conn, name, area) else now_ms()
                    # And in the console's own record (`core.sessions.filings`), which the agent cannot write.
                    filings_mod.removed(conn, name, area, stamp)
                    conn.execute("INSERT INTO area_seals (area, updated_ms) SELECT ?, ? WHERE EXISTS (SELECT 1 FROM space_layouts WHERE space = ? AND memory_sealed = 1) "
                                 "ON CONFLICT(area) DO UPDATE SET updated_ms = MIN(updated_ms, excluded.updated_ms)", (area, stamp, name))
                conn.execute("DELETE FROM space_watch_results WHERE space = ?", (name,))
                return conn.execute("DELETE FROM spaces WHERE name = ?", (name,)).rowcount > 0
        except sqlite3.Error as exc:
            raise StoreError(f"the space could not be removed ({exc})") from None


def _named_elsewhere(conn: sqlite3.Connection, name: str, area: str) -> bool:
    """Whether a space other than `name` names `area`; a manifest that does not read says yes, so the seal gets no owner."""
    for (manifest,) in conn.execute("SELECT manifest FROM spaces WHERE name != ?", (name,)):
        try:
            if str(json.loads(manifest)["memory"]["area"]).casefold() == area:
                return True
        except (ValueError, KeyError, TypeError):
            return True
    return False


def _space(name: str, manifest: str) -> Space:
    try:
        space = parse(json.loads(manifest))
    except ValueError:
        raise StoreError(f"the space {name} is not whole: its manifest no longer parses") from None
    if space.name != name:
        raise StoreError(f"the space {name} is not whole: its manifest names another")
    return space
