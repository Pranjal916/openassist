"""The composition root for what lower layers need of the loop without importing it (`[tool.importlinter]`).

Every process that might run a turn calls `register_hooks()` once, early; it is idempotent and always
re-registers the real functions, so a test's fake slot is reset.
"""

from __future__ import annotations
from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.inference import attempt as attempt_mod
from core.agent import toolbox as toolbox_mod
from core.agent.loop import relay as relay_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import resume as resume_mod
from core.agent.loop import run as run_mod
from core.agent.loop import runbus as runbus_mod
from core.jobs.scheduler import hooks as scheduler_hooks
from core.security import hooks as security_hooks
from core.security import reviewer as reviewer_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import delivery as delivery_mod
from core.agent.subagents import followup as followup_mod
from core.agent.subagents import tasks as subagents_mod
from core import chat as chat_mod


KNOB_ERRORS = (attempt_mod.ChainConfigError, reviewer_mod.ReviewerConfigError)


def validate_knobs() -> None:
    """Refuse to start on a bad chain-attempt or reviewer setting, naming its key (later reads degrade to defaults)."""
    attempt_mod.validate()
    reviewer_mod.validate()


class _SchedulerLoop:
    """The run pipeline the clock is handed; each method looks its function up at call time, so test patches apply."""

    async def execute_task(self, conn, *, on_event=None, **fields):
        # The scheduler's dispatch: a job (named by the daemon) goes to the agent's `/job` under a fresh
        # capability when one is configured; the host lane runs it here.
        job = fields.get("job")
        trace_id = fields.get("trace_id")
        if job and trace_id and cell_client.configured():
            return await relay_mod.run_job_in_the_room(
                str(job), str(trace_id), caps=fields.get("caps"))
        try:
            return await run_mod.execute_task(conn, run_mod.RunRequest(**fields), on_event=on_event)
        finally:
            # This lane skips `runbus.launch`, the terminal publisher, so the topic is ended here.
            if trace_id and runbus_mod.backlog_of(str(trace_id)):
                runbus_mod.publish_the_end(str(trace_id), {"trace_id": str(trace_id)})

    def plan_resume(self, conn, trace_id):
        return replay_mod.plan_resume(conn, trace_id)

    async def resume_run(self, conn, trace_id, *, from_crash=False):
        return await resume_mod.resume_run(conn, trace_id, from_crash=from_crash)

    def follow_run(self, trace_id, finish):
        return subagents_mod.follow_in_the_room(migrations.db_path(), trace_id, finish=finish)


#: What `core.jobs.scheduler.daemon.Daemon`, `run_job`, `tick` and `recover` are given as `loop`.
SCHEDULER_LOOP = _SchedulerLoop()


def register_hooks() -> None:
    def _release_subagent_grants_adapter(conn, trace_id, *, retry_decided=False):
        return subagents_mod.release_grants_of(conn, trace_id, retry_decided=retry_decided)

    scheduler_hooks.register_outside_content(
        lambda tool, output=None: toolbox_mod.outside_content(tool, output))
    security_hooks.register_release_subagent_grants(_release_subagent_grants_adapter)
    security_hooks.register_unreadable_call(toolbox_mod.unreadable)
    # A parent's follow-up turn once its tasks reported, and again when a waiting chat frees up.
    delivery_mod.on_report(followup_mod.after_a_report)
    sessions_mod.on_turn_ended(followup_mod.after_a_turn)
    followup_mod.register_turn(chat_mod.turn)
