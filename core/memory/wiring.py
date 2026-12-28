"""Where the memory door is built: `MemoryDoorAdapter` over `InProcessMemoryService`, and in the room that door wrapped so its changes are the console's (`adapters/remote.py`).

Apart from `door.py` so that module imports no adapter and the adapter can import its shapes. The
adapters are held as modules and `__all__` is the factory alone: the loop gets the door from here
and never the owner's API (`tests/architecture/test_memory_door.py` refuses the class names).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from core import runtime
from core.memory.adapters import door as adapter
from core.memory.adapters import inprocess
from core.memory.adapters import remote
from core.memory.door import MemoryDoor

__all__ = ["door_for"]


def door_for(conn: sqlite3.Connection | None = None,
             is_outside: Callable[[str, str], bool] | None = None) -> MemoryDoor:
    """The door over the folder and the index `conn` opens; without one a digest has no hits and a
    tool call leaves no row. `is_outside(tool, output)` says whether a tool's output came from
    outside the machine: it labels what a write keeps, and a door built without it labels every
    claim `tainted-derived`. In the room (`OPENASSIST_ROLE=agent`) the folder is read-only, every change is asked of the console, and the rows its door leaves are its own file's (`adapters/access.py`)."""
    room = runtime.service_role() == "agent"
    door = adapter.MemoryDoorAdapter(inprocess.InProcessMemoryService(conn), conn, is_outside, room=room)
    return remote.WritesThroughTheConsole(door, conn) if room else door
