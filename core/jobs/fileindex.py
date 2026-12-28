"""The scheduler's step that indexes the spaces' folders (`core.fileindex.app.scan`) over `fileindex.db` and
the Files plugin's read tools, composed here because `core.fileindex` reaches plugins and memory only
through ports. Not a `Job`: one unit (a folder listing or a batch of files) per tick that ran no job.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from core import datadir
from core.db import migrate as migrations
from core.fileindex.adapters.files import PluginFiles, given
from core.fileindex.adapters.store import SqliteIndex
from core.fileindex.app import scan
from core.fileindex.domain import parse
from core.fileindex.domain.model import Folder
from core.fileindex.ports import StoreError
from core.plugins.adapters import policystore
from core.spaces.adapters.store import SqliteSpaces
from core.tools.outputfilter import strip_secrets
from core.tools.watchread import WatchReads
from core.types import now_ms

__all__ = ["PluginFolders", "index_path", "is_secret", "plugins_of", "run_step"]


def is_secret(line: str) -> bool:
    """A line that names a secret and gives it, or holds a long key, a sign-in link or a one-time code (`core.tools.outputfilter`): the index keeps neither."""
    return parse.labelled(line) or bool(strip_secrets(line)[1])


class PluginFolders:
    """`ports.Folders` over the plugins' settings: the folders the owner gave the plugin, at the paths its room sees them. A plugin that is not whole has none."""

    def given(self, plugin: str) -> tuple[Folder, ...]:
        try:
            held = policystore.files().read(plugin)
        except (OSError, ValueError) as exc:
            raise StoreError(f"{plugin}: its folders could not be read ({exc})") from None
        return given(held.settings.files, plugin) if held is not None else ()


def database_of(conn: sqlite3.Connection) -> Path:
    """The database file `conn` is open on."""
    return Path(str(conn.execute("PRAGMA database_list").fetchone()[2]))


def index_path() -> Path:
    """`fileindex.db` on the console's own volume (`core.datadir.fileindex_dir`), never beside `openassist.db`, which the agent can read and write."""
    return datadir.fileindex_dir() / "fileindex.db"


def plugins_of(conn: sqlite3.Connection) -> list[str]:
    """The plugins whose folders an installed space indexes (`files` in its manifest), each once."""
    path = database_of(conn)
    return sorted({item.space.files for item in SqliteSpaces(lambda: migrations.connect(path)).installed() if item.space.files})


def run_step(conn: sqlite3.Connection, reads: WatchReads | None = None) -> str | None:
    """The next unit of indexing for the first plugin that has one, and what it was; None when there is nothing to do. `StoreError` when the index or the folders cannot be read."""
    index, reads = SqliteIndex(index_path()), reads or WatchReads()
    for plugin in plugins_of(conn):
        if said := scan.step(plugin, PluginFolders(), PluginFiles(plugin, reads), index, is_secret, now_ms()):
            return said
    return None
