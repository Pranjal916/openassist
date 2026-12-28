"""Write a file so that a reader, and a crash, see the old one or the new one and never half of either.

Below the layers so a process that only reads these files (the rooms broker) need not import the overlay.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from core import runtime
from core.util import shape

__all__ = ["atomic_write_bytes"]


def atomic_write_bytes(target: Path, data: bytes) -> None:
    """Temp file, fsync, `os.replace`, directory fsync: a crash mid-write leaves the previous file whole,
    and a crash after the rename leaves the rename on disk. Public: the overlay and the scheduler's
    authored schedules both need it (a half-written schedule will not load)."""
    shape.ensure_folder(target.parent)
    handle = tempfile.NamedTemporaryFile(
        "wb", dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp", delete=False)
    try:
        with handle as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            if runtime.in_container():
                # A temp file is born 0600; it takes its folder's shape (`deploy/uids.table`).
                # No other bit: services run under umask 0007.
                os.fchmod(out.fileno(), shape.modes(target.parent)[1] & 0o770)
        os.replace(handle.name, target)
        # The directory fsync makes the rename survive a power cut; without it a crash can resurrect
        # the old file (a revoked provider endpoint) while every caller believes the write landed.
        dir_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
