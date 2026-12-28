"""The run pipeline as the scheduler sees it: the four calls the clock makes up into the loop.

`core.agent.loop` sits above `core.jobs.scheduler`, so the clock cannot import `execute_task`, `plan_resume`,
`resume_run` or `follow_in_the_room`. `core.cli.owner` builds `Daemon(conn,
loop=core.agent.loop.bootstrap.SCHEDULER_LOOP)`; `run_job`, `tick` and `recover` take the same object. It is
required, so a clock with no loop fails at the call rather than silently not running a job.
`execute_task` takes keywords rather than a `RunRequest`, so the loop's type is not imported either.
"""

from __future__ import annotations

from typing import Any, Callable, Protocol


class ResumePlan(Protocol):
    """What `core.agent.loop.replay.plan_resume` returns, read structurally."""

    resumable: bool
    reason: str


class RunOutcome(Protocol):
    """What `execute_task` and `resume_run` return, read structurally."""

    ok: bool
    status: str
    output: str
    trace_id: str
    events: int


class Loop(Protocol):
    async def execute_task(self, conn: Any, *, on_event: Any = None, **request_fields: Any) -> RunOutcome: ...

    def plan_resume(self, conn: Any, trace_id: str) -> ResumePlan: ...

    async def resume_run(self, conn: Any, trace_id: str, *, from_crash: bool = False) -> RunOutcome: ...

    def follow_run(self, trace_id: str, finish: Callable[[Any, Any], Any]) -> bool:
        """Follow a run the agent is still running and call `finish(conn, outcome)` when it ends: how a restarted
        clock takes back an occurrence the agent is finishing. False when this process already follows that trace."""
        ...
