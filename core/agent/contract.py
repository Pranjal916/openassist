"""The loop seam: what a caller needs from an agent loop, and nothing else.

`AgentLoop` is the one implementation; `tests/architecture/test_loop_seam.py` holds the member list and
the count. `run_task` is an async stream, so a cap can stop a run mid-stream and partial output survives.
Per-run state the executor seeds on the loop is deliberately not part of the seam.
"""

from __future__ import annotations

from typing import AsyncIterator, Protocol, runtime_checkable

from core.types import Caps, Context, Event, Task


@runtime_checkable
class LoopAdapter(Protocol):
    """One agent loop behind the narrow interface `core.agent.loop.executors` drives."""

    #: Read once the stream has ended: how the run finished and the answer text it leaves.
    last_status: str
    last_output: str

    def run_task(self, task: Task, ctx: Context, caps: Caps) -> AsyncIterator[Event]:
        """Run `task`, streaming events: enforce `caps` mid-stream, end with a terminal event whose `status`
        says how, and surface ordinary failures as a status, not an exception."""
        ...
