"""Reads of the console's own rows no screen model owns: the database file, layout prefs, schema version, plugin changes."""

from __future__ import annotations

import sqlite3

from core.db import migrate as migrations


def opened_file(conn: sqlite3.Connection) -> str:
    """The file the live connection opened as `main` (observed, never re-derived from config), or ""."""
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row["name"] == "main":
            return row["file"] or ""
    return ""


def schema_version(conn: sqlite3.Connection) -> int:
    """The newest migration applied: read, never hardcoded, so the browser sees the database it talks to."""
    return int(migrations.applied_version(conn))


def ui_layout(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """`(key, json)` of every page pref but the theme, which each browser keeps for itself."""
    return conn.execute("SELECT key, json FROM ui_prefs WHERE key <> 'theme'").fetchall()


def plugin_change_rows(conn: sqlite3.Connection, *, plugin: str | None, since: int, cursor: int, limit: int) -> list[sqlite3.Row]:
    """`plugin_changes` newest first, filtered by plugin, `since` (epoch ms) and id `cursor` when given."""
    where, args = ("WHERE plugin = ?", [plugin]) if plugin else ("WHERE 1", [])
    if since:
        where, args = f"{where} AND at >= ?", [*args, since]
    if cursor:
        where, args = f"{where} AND id < ?", [*args, cursor]
    return conn.execute(f"SELECT id, plugin, at, says FROM plugin_changes {where} ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()
