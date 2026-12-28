"""Act inside a directory the agent can write without following a link it planted there.

The agent can change a path under `/data` between the console's check and its act (`ln -s /policy
/data/skills`), so a check on the path string is raced. The rule (`deploy/volume-init.py`): never act
on a path after looking at it. The directory is opened once with `O_NOFOLLOW` and everything after is
relative to that handle (`dir_fd`). A link inside is never followed: `shutil.rmtree` must promise
`avoids_symlink_attacks`, or nothing is removed.

`opened` does the opening, so no caller forgets the flag. `make`, `write`, `fill` and `open_file` refuse
a link at any name and create files exclusively; `walk` skips what the agent planted; `read_folder`
reads a folder once into memory, so a bundle is hashed and copied from the same bytes.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

from core.util import shape

__all__ = ["children", "descend", "fill", "make", "open_file", "opened", "read_folder", "remove", "walk", "write"]

_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _plain(name: str) -> bool:
    """A name directly inside a directory: not empty, not a dot segment, no separator, no NUL."""
    return bool(name) and name not in (".", "..") and "/" not in name and "\0" not in name


@contextmanager
def opened(root: Path) -> Iterator[int | None]:
    """A handle on the directory `root`, or `None` when it is missing, is not a directory, or is a link (or anything else cannot be opened
    as one). The handle is closed on leaving."""
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        yield None
        return
    try:
        yield fd
    finally:
        os.close(fd)


def children(fd: int) -> list[str]:
    """The names directly inside the opened directory; none when it cannot be read."""
    try:
        return os.listdir(fd)
    except OSError:
        return []


def remove(fd: int, name: str) -> bool:
    """Remove the folder `name` directly inside the opened directory and say whether it is gone. A name
    that is not plain, a link at that name, or an `rmtree` that cannot work from a handle removes nothing."""
    if not _plain(name) or not shutil.rmtree.avoids_symlink_attacks:
        return False
    try:
        shutil.rmtree(name, ignore_errors=True, dir_fd=fd)
        os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except (OSError, NotImplementedError):
        return False
    return False


def make(fd: int, name: str) -> None:
    """Make the folder `name` directly inside the opened directory, exclusively: a name that is taken (a link included) is `FileExistsError`,
    and one that is not a plain name is `OSError`."""
    if not _plain(name):
        raise OSError(f"{name!r} is not a plain name")
    os.mkdir(name, shape.modes(fd)[0], dir_fd=fd)


def write(fd: int, parts: Sequence[str], body: bytes, *, replace: bool = False) -> None:
    """Write `body` to the file at `parts` (plain names) under the opened directory, making folders on the
    way. A link at any name, or an existing file, is `OSError`. With `replace` the file must exist, is
    truncated and written, and no folder is made."""
    if not parts or not all(_plain(name) for name in parts):
        raise OSError(f"{'/'.join(parts)!r} is not a path of plain names")
    here = os.dup(fd)
    try:
        for name in parts[:-1]:
            if not replace:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(name, shape.modes(here)[0], dir_fd=here)
            below = os.open(name, _DIR, dir_fd=here)
            os.close(here)
            here = below
        how = os.O_WRONLY | os.O_NOFOLLOW | (os.O_TRUNC if replace else os.O_CREAT | os.O_EXCL)
        _drop(os.open(parts[-1], how, shape.modes(here)[1], dir_fd=here), body)
    finally:
        os.close(here)


def _drop(out: int, body: bytes) -> None:
    with os.fdopen(out, "wb") as handle:
        handle.write(body)


def descend(fd: int, parts: Sequence[str]) -> int:
    """A handle on the folder at `parts` (plain names), opened one step at a time without following a
    link. The caller closes it. `OSError` for a missing step, a non-folder, a link or a non-plain name."""
    if not parts or not all(_plain(name) for name in parts):
        raise OSError(f"{'/'.join(parts)!r} is not a path of plain names")
    here = os.dup(fd)
    try:
        for name in parts:
            below = os.open(name, _DIR, dir_fd=here)
            os.close(here)
            here = below
    except BaseException:
        os.close(here)
        raise
    return here


def read_folder(root: Path, parts: Sequence[str]) -> dict[str, bytes]:
    """Every file of the folder at `parts` below `root`, by posix path, nothing followed: a link anywhere,
    or an entry neither file nor folder, is `OSError`. The bytes are in memory, so what the caller writes
    is what it hashed."""
    with opened(root) as fd:
        if fd is None:
            raise OSError("the folder is not a plain folder")
        below = descend(fd, parts)
        try:
            return _read(below, "", [0])
        finally:
            os.close(below)


#: The most a bundle may hold. The files were in the install's memory once; this keeps a folder grown on the agent's volume from filling the console's.
MAX_FOLDER_BYTES = 32 << 20


def _read(here: int, below: str, total: list[int]) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for name in os.listdir(here):
        kind = os.stat(name, dir_fd=here, follow_symlinks=False).st_mode
        path = f"{below}/{name}" if below else name
        if stat.S_ISDIR(kind):
            inner = os.open(name, _DIR, dir_fd=here)
            try:
                out.update(_read(inner, path, total))
            finally:
                os.close(inner)
        elif stat.S_ISREG(kind):
            # O_NONBLOCK: a pipe swapped in since the stat opens at once and is refused below, rather than holding the install.
            read = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=here)
            try:
                if not stat.S_ISREG(os.fstat(read).st_mode):
                    raise OSError(f"{path!r} is not a file")
                with os.fdopen(read, "rb", closefd=False) as handle:
                    out[path] = handle.read(MAX_FOLDER_BYTES - total[0] + 1)
            finally:
                os.close(read)
            total[0] += len(out[path])
            if total[0] > MAX_FOLDER_BYTES:
                raise OSError("the folder holds more than a bundle may")
        else:
            raise OSError(f"{path!r} is neither a file nor a folder")
    return out


def fill(fd: int, name: str, files: Mapping[str, bytes]) -> None:
    """Write `files` (posix paths inside the folder to their bytes) into the folder `name`, which must already exist inside the opened directory.
    Each file is made exclusively and relative to the handle (`write`), so nothing lands anywhere but under that folder."""
    for path, body in files.items():
        write(fd, [name, *path.split("/")], body)


def walk(root: Path, keep: Callable[[str, bool], bool] = lambda name, folder: True) -> Iterator[tuple[str, BinaryIO]]:
    """Every regular file below `root`, in name order, as `(posix path, open file)`, no link followed.

    `root` opens once (a link or missing folder is `OSError`); each entry opens relative to its parent
    with `O_NOFOLLOW`, and a link, pipe, device, socket or vanished name is skipped, never waited on.
    A false `keep(name, is_folder)` drops the entry. The file stays open until the generator moves on."""
    with opened(root) as fd:
        if fd is None:
            raise OSError("the folder is not a plain folder")
        yield from _walk(fd, "", keep)


def _walk(here: int, below: str, keep: Callable[[str, bool], bool]) -> Iterator[tuple[str, BinaryIO]]:
    for name in sorted(os.listdir(here)):
        path = f"{below}/{name}" if below else name
        try:
            kind = os.stat(name, dir_fd=here, follow_symlinks=False).st_mode
            if not keep(name, stat.S_ISDIR(kind)):
                continue
            if stat.S_ISDIR(kind):
                inner = os.open(name, _DIR, dir_fd=here)
            elif stat.S_ISREG(kind):
                # O_NONBLOCK: a pipe swapped in since the stat opens at once and is refused below, rather than holding the walk.
                inner = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=here)
            else:
                continue
        except OSError:
            continue
        try:
            if stat.S_ISDIR(kind):
                yield from _walk(inner, path, keep)
            elif stat.S_ISREG(os.fstat(inner).st_mode):
                with os.fdopen(inner, "rb", closefd=False) as handle:
                    yield path, handle
        finally:
            os.close(inner)


def open_file(fd: int, parts: Sequence[str], flags: int, mode: int | None = None, *, make_folders: bool = True) -> int:
    """A descriptor for the file at `parts` below the opened directory, opened with `flags` and
    `O_NOFOLLOW`: a link anywhere on the way, a non-plain name or a non-regular file is `OSError`, and
    the open never waits. `make_folders` makes missing folders; new entries take their folder's shape
    (`core.util.shape`) unless `mode` says otherwise. The caller closes it (trails, locks)."""
    if not parts or not all(_plain(name) for name in parts):
        raise OSError(f"{'/'.join(parts)!r} is not a path of plain names")
    here = os.dup(fd)
    try:
        for name in parts[:-1]:
            if make_folders:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(name, shape.modes(here)[0], dir_fd=here)
            below = os.open(name, _DIR, dir_fd=here)
            os.close(here)
            here = below
        # O_NONBLOCK: a planted pipe would block the open (with the caller's lock held); without a
        # reader it fails at once (ENXIO), with one it is refused below.
        out = os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, shape.modes(here)[1] if mode is None else mode, dir_fd=here)
        if not stat.S_ISREG(os.fstat(out).st_mode):
            os.close(out)
            raise OSError(f"{'/'.join(parts)!r} is not a regular file")
        return out
    finally:
        os.close(here)
