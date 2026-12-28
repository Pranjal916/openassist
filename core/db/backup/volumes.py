"""The volumes the console can read, on disk: notes (`OPENASSIST_MEMORY_DIR`), write trail
(`OPENASSIST_MEMWRITE_DIR`) and approved rules (`OPENASSIST_POLICY_DIR`); never the vault.

The walk hands out open descriptors, not paths: the notes are the agent's to write, so a note swapped for a
link (to `/proc/self/environ`) would be sealed with the console's keys in it. Each entry is opened relative to
its folder's descriptor with `O_NOFOLLOW`; only the volume's own folder (the operator's setting) is followed.
"""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Generator, Mapping
from pathlib import Path

__all__ = ["DEPTH", "DiskVolumes"]

#: How many folders deep a volume is read. A real set of notes is a few levels; a tree deeper than this is made, and one open descriptor per level is the price of reading it safely.
DEPTH = 64
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
#: `O_NONBLOCK` so that a pipe put where a note was is not waited on: it is opened, measured as no file and refused.
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def _changed(arc: str) -> ValueError:
    return ValueError(f"Not backed up: {arc} changed while it was being read. Try again once nothing is writing to it.")


class DiskVolumes:
    def __init__(self, roots: Mapping[str, Path]) -> None:
        self._roots = {name: path for name, path in roots.items() if path.is_dir()}

    def roots(self) -> Mapping[str, Path]:
        return self._roots

    def files(self, volume: str) -> Generator[tuple[str, int], None, None]:
        """The volume's folder, then every folder and regular file under it, as (archive name, open
        descriptor), folders first, name order, never through a link; other types are passed over. A
        descriptor is valid until the next is asked for. `ValueError` for an entry that changed between
        listing and opening."""
        top = os.open(self._roots[volume], os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            yield from self._within(top, volume, 0)
        finally:
            os.close(top)

    def _within(self, here: int, arc: str, depth: int) -> Generator[tuple[str, int], None, None]:
        """`here` is open and is the folder named `arc`: it is given out, then what it holds."""
        yield arc, here
        if depth >= DEPTH:
            raise ValueError(f"Not backed up: {arc} is more than {DEPTH} folders deep.")
        dirs: list[str] = []
        files: list[str] = []
        for name in sorted(os.listdir(here)):
            try:
                mode = os.stat(name, dir_fd=here, follow_symlinks=False).st_mode
            except OSError:
                continue
            if stat.S_ISDIR(mode):
                dirs.append(name)
            elif stat.S_ISREG(mode):
                files.append(name)
        for name in dirs:
            if (fd := self._open(here, name, _DIR, f"{arc}/{name}", stat.S_ISDIR)) is not None:
                try:
                    yield from self._within(fd, f"{arc}/{name}", depth + 1)
                finally:
                    os.close(fd)
        for name in files:
            if (fd := self._open(here, name, _FILE, f"{arc}/{name}", stat.S_ISREG)) is not None:
                try:
                    yield f"{arc}/{name}", fd
                finally:
                    os.close(fd)

    @staticmethod
    def _open(here: int, name: str, flags: int, arc: str, kind) -> int | None:  # noqa: ANN001
        """The entry as an open descriptor, or None for one that was removed since it was listed. A link where a folder or a file was, or something of another kind, is a swap."""
        try:
            fd = os.open(name, flags, dir_fd=here)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENXIO, errno.EISDIR):
                raise _changed(arc) from None
            raise
        if not kind(os.fstat(fd).st_mode):
            os.close(fd)
            raise _changed(arc)
        return fd
