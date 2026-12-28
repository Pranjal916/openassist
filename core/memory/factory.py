"""`service(conn)`: the one way code outside `core.memory` gets the owner's memory API.

The adapter (`adapters/inprocess.py`) stays behind the `core.memory` import contract; a caller names
this function and the port (`ports.py`, `claimverbs.py`) for its shapes and errors. `conn` may be left
out by a caller that only reads the folder (see `InProcessMemoryService.__init__`).
"""

from __future__ import annotations

import sqlite3

from core.memory.adapters.inprocess import InProcessMemoryService

__all__ = ["service"]


def service(conn: sqlite3.Connection | None = None) -> InProcessMemoryService:
    """The owner's memory API over the folder and the index `conn` opens."""
    return InProcessMemoryService(conn)
