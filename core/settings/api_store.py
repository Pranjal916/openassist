"""The console's write of the page layout prefs (`ui_prefs`), for `PUT /ui/layout`. The route checks the body."""

from __future__ import annotations

import json
import sqlite3

__all__ = ["save_ui_prefs"]


def save_ui_prefs(conn: sqlite3.Connection, prefs: dict, *, now: int) -> None:
    """Upsert each key's JSON, clipped to the column's bounds, and commit."""
    for key, value in prefs.items():
        conn.execute(
            "INSERT INTO ui_prefs (key, json, updated_ms) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET json = excluded.json, "
            "updated_ms = excluded.updated_ms",
            (str(key)[:64], json.dumps(value)[:20000], now))
    conn.commit()
