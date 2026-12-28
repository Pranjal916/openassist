"""Create a SQLite file the other service's uid can also write.

Under the container umask (0007) a new database is 0640, but `console` and `agent` (separate uids,
one gid) both write the state database. SQLite gives `-wal`/`-shm` the database's mode, so 0660 at
birth makes all three right. Outside a container this does nothing.
"""

from __future__ import annotations

import os
from pathlib import Path

from core import runtime


def _special(path: str | os.PathLike) -> bool:
    """SQLite names that are not files (`:memory:`, the empty name, a `file:` URI); creating one
    would make a literal file or fail on the read-only root."""
    name = os.fspath(path)
    return name in ("", ":memory:") or str(name).startswith("file:")


def create_group_writable(path: str | os.PathLike) -> None:
    """An empty 0660 file at `path` if there is none (SQLite reads an empty file as a new
    database). An existing file is left exactly as it is."""
    if not runtime.in_container() or _special(path):
        return
    try:
        fd = os.open(Path(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
    except FileExistsError:
        return
    os.close(fd)
