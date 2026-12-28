# core.scheduler

What OpenAssist does when nobody asked. It decides when to call a job; `core.jobs` holds the job's code. Each
module's docstring says its job.

Rules for an editor:

- **Boot recovery never runs an occurrence twice** (`daemon.recover`): one the agent is still running is followed to
  its end within what is left of its own budget (`queue.budget_s`; past it, failed with
  `outcomes.PAST_ITS_BUDGET`); one the agent does not hold is failed with the restart's sentence.
- **`ok` is not done** (`honest.py`): a run where every tool failed or was refused, or that did nothing and said
  nothing, is `unfinished`, not `failed`, and not retried.
- **The clock watches itself** (`selfwatch.py`): it exits when its loop has not come round for longer than the
  longest occurrence may take (`wedged_after_s`, from the schedule; a handler's ceiling is
  `job.HANDLER_JOB_CAPABILITY_TTL_S`), and the console's supervisor starts it again. The loop beats between
  occurrences, attempts and recovered rows.
- **It calls the loop without importing it**: `loopport.Loop` is handed in (`core.loop.bootstrap.SCHEDULER_LOOP`).
- On a tick that ran no job it reads the spaces' due watch rules and takes the file index's next unit.
- `ready.py`: the first pass waits until the sentinel, hostd and the agent answer; `/health` reads it.

Tests: `tests/scheduler/`, `tests/security/test_four_rails.py`.
