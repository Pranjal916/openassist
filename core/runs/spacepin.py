"""The space a run was started in, held in this process for the run's life.

SECURITY: a space decides which sealed areas a turn reads (`core.memory.app.spacescope`), and `sessions.space`
and `runs.conversation_id` are agent-writable. A run the console started in a space it vouches for
(`core/channels/adapters/threads.py`) carries it on `RunRequest.space_is_pinned`; `execute_task` holds it
here, and `space_of_run` answers it whatever the rows say. An unpinned run is read from its rows.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

__all__ = ["held", "pinned"]

_PINNED: dict[str, str | None] = {}
_LOCK = threading.Lock()


@contextmanager
def held(trace_id: str, space: str | None) -> Iterator[None]:
    """Pin run `trace_id` to `space` (None: no space) until the block ends."""
    with _LOCK:
        _PINNED[trace_id] = space
    try:
        yield
    finally:
        with _LOCK:
            _PINNED.pop(trace_id, None)


def pinned(trace_id: str | None) -> tuple[bool, str | None]:
    """(True, the space) for a run held here; (False, None) for any other, whose space its rows say."""
    if not trace_id:
        return False, None
    with _LOCK:
        if trace_id in _PINNED:
            return True, _PINNED[trace_id]
    return False, None
