"""Whether a plugin's key works now, as its latest call found it (`plugin_key_refused`, migration 163).

A call failing on a refused key marks the plugin; its next answered call, a new key, a finished sign-in or
removal clears it. Other failures leave the mark. Written only where every plugin answer passes
(`RoomSession._failed`). Best effort and display only: never changes or delays a call.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from core.db import migrate as migrations
from core.plugins.adapters.policystore import PolicyStore
from core.plugins.domain.secret import SecretKind
from core.spaces.domain.failure import REFUSED, why
from core.types import now_ms

__all__ = ["KeyRefusals", "Refused", "note", "signs_in"]

logger = logging.getLogger(__name__)
#: How long a mark's write waits for another writer's lock before it is dropped (the database's own wait is 30 s, far too long to hold a plugin's answer).
_WAIT_MS = 250


@dataclass(frozen=True)
class Refused:
    """The latest call of a plugin was refused for its key: when, and which tool it was."""

    at_ms: int
    tool: str


class KeyRefusals:
    def __init__(self, connect: Callable[[], sqlite3.Connection] = migrations.connect) -> None:
        self._connect = connect

    def note(self, plugin: str, tool: str, failure: str | None) -> None:
        """What one call of `plugin` found: `failure` is None for a call that answered, else its failure sentence. Never raises."""
        refused = failure is not None and why(failure) == REFUSED
        if failure is not None and not refused:
            return
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                # Read first, write only a change, never wait long for the lock: a working call never queues.
                conn.execute(f"PRAGMA busy_timeout = {_WAIT_MS}")
                if refused:
                    conn.execute("INSERT INTO plugin_key_refused (plugin, at_ms, tool) VALUES (?, ?, ?) "
                                 "ON CONFLICT(plugin) DO UPDATE SET at_ms = excluded.at_ms, tool = excluded.tool", (plugin, now_ms(), tool))
                elif conn.execute("SELECT 1 FROM plugin_key_refused WHERE plugin = ?", (plugin,)).fetchone() is not None:
                    conn.execute("DELETE FROM plugin_key_refused WHERE plugin = ?", (plugin,))
        except sqlite3.Error as exc:
            logger.warning("%s: whether its key works could not be written (%s)", plugin, exc)

    def clear(self, plugin: str) -> None:
        """A new key was stored for `plugin`: the refusal was the old key's. Never raises."""
        self.note(plugin, "", None)

    def signed_in(self, store: PolicyStore) -> list[str]:
        """A sign-in finished: every signing-in plugin loses its mark (whose grant it was is hostd's to know); a still-bad
        one is marked again. Returns every such plugin. Never raises."""
        marked = self.all()
        names = [name for name in store.names() if signs_in(store, name)]
        for name in names:
            if name in marked:
                self.clear(name)
        return names

    def all(self) -> dict[str, Refused]:
        """Every plugin whose latest call was refused for its key. Empty when the table cannot be read: a page then marks none."""
        try:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute("SELECT plugin, at_ms, tool FROM plugin_key_refused").fetchall()
        except sqlite3.Error as exc:
            logger.warning("which plugins' keys were refused could not be read (%s)", exc)
            return {}
        return {str(row[0]): Refused(int(row[1]), str(row[2])) for row in rows}


def signs_in(store: PolicyStore, name: str) -> bool:
    """Whether `name`'s card holds a sign-in (an OAuth grant), which is fixed by signing in again, not in the vault."""
    spec = store.spec(name)
    return spec is not None and any(row.kind is SecretKind.OAUTH for row in spec.secrets or ())


def note(plugin: str, tool: str, failure: str | None) -> None:
    """`KeyRefusals.note` on this process's database, if it has one; never creates one."""
    if migrations.db_path().is_file():
        KeyRefusals().note(plugin, tool, failure)
