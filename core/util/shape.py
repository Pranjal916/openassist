"""A new file or folder on a volume takes the shape of the folder it goes into.

`deploy/volume-init.py` sets each volume's modes from `deploy/uids.table`: 2770/0660 where the group
writes, 2750/0640 where it reads, 0700/0600 where it may not come in. Under umask 0007 the usual
0o777/0o666 would leave a group-writable file where the group may only read, so a writer creates
with its folder's shape. Those modes are a ceiling, also cut to the folder's own bits.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import BinaryIO

__all__ = ["modes", "ensure_folder", "open_lock"]


def modes(directory: str | os.PathLike | int) -> tuple[int, int]:
    """`(folder mode, file mode)` to create with inside `directory` (a path or descriptor), before the
    umask: `0o777`/`0o666` where the group writes, `0o755`/`0o644` where it reads, `0o700`/`0o600` where
    it may not come in; group and other bits the folder lacks are dropped."""
    held = os.stat(directory).st_mode & 0o777
    group = held & 0o070
    folder, file = (0o777, 0o666) if group & 0o020 else (0o755, 0o644) if group else (0o700, 0o600)
    ceiling = held | 0o700
    return folder & ceiling, file & ceiling


def ensure_folder(path: Path) -> None:
    """`path` and every folder above it that is missing, each made in the shape of the folder it goes into (`Path.mkdir(parents=True)` makes the ones above with one
    shape and the last with another, neither of them the volume's)."""
    missing = []
    while not path.is_dir():
        missing.append(path)
        path = path.parent
    for folder in reversed(missing):
        try:
            os.mkdir(folder, modes(folder.parent)[0])
        except FileExistsError:
            if not folder.is_dir():
                raise


def open_lock(path: Path) -> BinaryIO:
    """The lock file at `path`, opened for appending (`a+b`) and made, with its folder, in the shape of the folder it is in. The caller `flock`s it and closes it."""
    ensure_folder(path.parent)
    return os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, modes(path.parent)[1]), "a+b")
