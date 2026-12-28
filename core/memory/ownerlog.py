"""The owner's read of the memory access log: the Protocol and the row it answers.

The door writes a row for each call a turn makes and reads none back (`core.memory.door`); the log is
the owner's to read, so `InProcessMemoryService` implements `AccessLog` beside `MemoryService`
(`tests/memory/test_memory_door.py` holds the two together) and the loop never reaches it
(`tests/architecture/test_memory_door.py`). The rows are in two files, the console's `memory_access` and
the room's own `memory_reads` in `agent.db` (`adapters/access.py`); the log reads both as one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

__all__ = ["AccessLog", "Access"]


@dataclass(frozen=True)
class Access:
    """One row of the log. `id` is its place in it (its time and which file it is in), not a table's row id: it is what `before` takes. `posture` is `memory`, `internet`, both joined by `+`, or `clean`:
    the sentinel's word for the call, never `""` once it has answered; `""` is an answer that was
    malformed or carried none, unknown and not clean. `paths` are the notes a digest or a search
    handed over; the log keeps no text."""

    id: int
    at: int
    run: str
    call: str
    tool: str
    posture: str
    namespace: str
    path: str
    paths: tuple[str, ...]
    nbytes: int
    #: `digest`, `read`, `search`, `write`, `held` (a write waiting for the owner) or `refused`.
    kind: str = ""


@runtime_checkable
class AccessLog(Protocol):
    def access_log(self, *, run: str = "", tool: str = "", since: int = 0, before: int = 0,
                   limit: int = 50) -> list[Access]:
        """Newest first: at most `limit` rows of `run` and `tool` (any when empty), from `since`
        (epoch ms) on, and below the id `before` (any when 0)."""
        ...
