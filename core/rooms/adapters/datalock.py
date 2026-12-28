"""One broker to a data directory.

`Broker.reclaim` removes every room the directory's owner holds, so a second broker on the same directory (`docker compose exec rooms openassist rooms`) would
remove the running one's live rooms before it failed to bind the socket. The lock is taken before the journal is opened or the engine asked, and held until
the process ends: a second broker is refused with nothing touched.
"""

from __future__ import annotations

import fcntl
from pathlib import Path
from typing import BinaryIO

from core.util import shape

__all__ = ["BrokerRunning", "FILE", "take"]

FILE = "broker.lock"


class BrokerRunning(RuntimeError):  # noqa: N818
    """Another broker holds this data directory."""


def take(directory: Path) -> BinaryIO:
    """The directory's lock, held until the returned file is closed or the process ends."""
    handle = shape.open_lock(directory / FILE)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise BrokerRunning(f"another broker already runs on {directory}") from exc
    return handle
