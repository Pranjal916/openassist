"""The lines of a plugin's activity that the owner's changes write (`plugin_changes`, migration 120): the newest `KEEP` of each plugin's, so
a plugin tuned for a month holds a few kilobytes, and removing the plugin leaves them."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable

from core.plugins.ports import Change, StoreError
from core.types import now_ms

__all__ = ["KEEP", "PluginChanges"]

KEEP = 200


class PluginChanges:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    def record(self, plugin: str, says: str) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("INSERT INTO plugin_changes (plugin, at, says) VALUES (?, ?, ?)", (plugin, now_ms(), says))
                conn.execute("DELETE FROM plugin_changes WHERE plugin = ? AND id NOT IN "
                             "(SELECT id FROM plugin_changes WHERE plugin = ? ORDER BY id DESC LIMIT ?)", (plugin, plugin, KEEP))
        except sqlite3.Error as exc:
            raise StoreError(f"the activity could not be written ({exc})") from None

    def recent(self, plugin: str, limit: int) -> tuple[Change, ...]:
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute("SELECT at, says FROM plugin_changes WHERE plugin = ? ORDER BY id DESC LIMIT ?", (plugin, limit)).fetchall()
        return tuple(Change(int(row[0]), str(row[1])) for row in rows)
