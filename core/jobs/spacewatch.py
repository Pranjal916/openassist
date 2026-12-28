"""The scheduler's step that reads the spaces' watch rules (`docs/specs/spaces.md`):
`core.spaces.app.watch.run_due` over the product's database and the plugins' `Reads`, composed here
because `core.spaces` reaches plugins only through ports.

Not a `Job`: a rule may ask for every five minutes, and what is read is chosen by the owner's spaces. It
runs serially on a tick that ran no job. SECURITY: the clock decides and the agent reads
(`core.tools.watchread`): the broker grants a room call to the agent alone and the sentinel decides each read.
"""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path
from urllib.parse import quote

from core.db import migrate as migrations
from core.plugins.adapters import keys, policystore
from core.plugins.adapters.keys import KeyRefusals
from core.runs import notices
from core.spaces.adapters.results import SqliteResults
from core.spaces.adapters.store import SqliteSpaces
from core.spaces.app.watch import Ran, run_due
from core.tools.watchread import WatchReads

__all__ = ["Ran", "file_of", "run_step"]


def file_of(conn: sqlite3.Connection) -> Path:
    """The database file `conn` is open on, read on the connection's own thread: `run_step` runs on another, and its adapters open and close connections of
    their own, so the daemon's is never shared or closed."""
    return Path(str(conn.execute("PRAGMA database_list").fetchone()[2]))


def run_step(path: Path, reads: WatchReads | None = None) -> list[Ran]:
    """Read the rules that are due, at most a few, over the database at `path`. `StoreError` when the spaces or their results cannot be read or written.
    A rule this pass paused on a rejected key marks its plugin's key rejected (the Plugins page) and is told to the owner once (`notices.tell_owner`)."""
    ran = run_due(SqliteSpaces(lambda: migrations.connect(path)), SqliteResults(lambda: migrations.connect(path)), reads or WatchReads())
    for read in ran:
        if read.paused:
            KeyRefusals(lambda: migrations.connect(path)).note(read.plugin, read.tool, read.says)
            name = quote(read.plugin, safe="")
            fix, where = (("Sign in again on its page", f"/plugins/{name}#plugin-sign-in") if _signs_in(read.plugin)
                          else ("Replace it in the vault", f"/vault?replace={name}"))
            with contextlib.closing(migrations.connect(path)) as conn:
                notices.tell_owner(conn, f"plugin-key:{read.plugin}", f"{read.plugin}'s watches",
                                   f"{read.plugin} rejected its key or sign-in twice in a row, so its watches are paused. {fix} and they start again.",
                                   where=where)
    return ran


def _signs_in(plugin: str) -> bool:
    """Whether `plugin` signs in with an account, whose fix is its sign-in and not the vault; False when its card cannot be read."""
    try:
        return keys.signs_in(policystore.files(), plugin)
    except Exception:                                                      # noqa: BLE001
        return False
