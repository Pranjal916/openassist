"""The last result of each watch rule, in the `space_watch_results` table of `openassist.db` (migration 124): one row per rule, replaced by each
run, so a month of use adds no row. A row that no longer reads back whole is a `StoreError` and never a rule with no result."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable

from core.spaces.ports import Result, StoreError

__all__ = ["SqliteResults"]


class SqliteResults:
    def __init__(self, connect: Callable[[], sqlite3.Connection]) -> None:
        self._connect = connect

    def of(self, space: str) -> dict[str, Result]:
        try:
            with contextlib.closing(self._connect()) as conn:
                rows = conn.execute("SELECT rule, result, read_at, error, at, fails FROM space_watch_results WHERE space = ?", (space,)).fetchall()
        except sqlite3.Error as exc:
            raise StoreError(f"the watch results could not be read ({exc})") from None
        return {str(row[0]): _result(space, *row) for row in rows}

    def keep(self, space: str, result: Result) -> None:
        data = None if result.data is None else json.dumps(result.data, sort_keys=True, separators=(",", ":"))
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute(
                    "INSERT INTO space_watch_results (space, rule, result, read_at, error, at, fails) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(space, rule) DO UPDATE SET result = excluded.result, read_at = excluded.read_at, "
                    "error = excluded.error, at = excluded.at, fails = excluded.fails",
                    (space, result.rule, data, result.read_ms if data is not None else None, result.error or None, result.at_ms, result.fails))
        except sqlite3.Error as exc:
            raise StoreError(f"the watch result could not be written ({exc})") from None

    def rearm(self, space: str, rule: str) -> bool:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                return conn.execute("UPDATE space_watch_results SET fails = 0, at = 0 WHERE space = ? AND rule = ? AND error IS NOT NULL", (space, rule)).rowcount > 0
        except sqlite3.Error as exc:
            raise StoreError(f"the watch result could not be re-armed ({exc})") from None

    def drop(self, space: str, rule: str) -> None:
        try:
            with contextlib.closing(self._connect()) as conn, conn:
                conn.execute("DELETE FROM space_watch_results WHERE space = ? AND rule = ?", (space, rule))
        except sqlite3.Error as exc:
            raise StoreError(f"the watch result could not be removed ({exc})") from None


def _result(space: str, rule: str, data: str | None, read_ms: int | None, error: str | None, at_ms: int, fails: int) -> Result:
    try:
        body = None if data is None else json.loads(data)
        if body is not None and not isinstance(body, dict):
            raise ValueError("not an object")
    except ValueError:
        raise StoreError(f"the watch result of {space}/{rule} is not whole: it no longer reads as an object") from None
    return Result(rule, body, error or "", int(at_ms), None if read_ms is None else int(read_ms), int(fails or 0))
