# core.jobs

Jobs the scheduler runs. A job is ordinary code plus a schedule entry; `core.scheduler` holds the clock and the
queue, this package what runs. `manifest.py` is the register of jobs this build ships and what each writes; each
module's docstring says its job.

Rules for an editor:

- **A job asks a model through `asker.py`**, on the background role's model (`models.background`), in this process.
  `JsonAsk` is one metered call answered by one JSON object; it answers `core.goals.ports.Asker` and
  `core.topics.ports.Grouper`, so those packages reach no model.
- **Embedding and the private marks file rebuild off the turns path** (`embed.py`, `marks.py`, one at a time on
  `offthread.py`); a failure is a receipt on Today.
- **The analyst** (`analyst*.py`, [analyst](../../docs/specs/analyst.md)) refuses to start when a knob of
  `analyst` in `config/policy.json` is missing; its weekly negative controls plant two faults in a copy of the day's
  rows (`analyst_controls.py`).
- `security_reader.py` reads yesterday's sentinel decisions as its own scoped principal.
- `spacewatch.py` is a scheduler step, not a `Job`: a watch rule asks for minutes, the schedule offers `day` and `week`.

Tests: `tests/jobs/`, `tests/reads/test_job_cards.py`, `tests/scheduler/test_job_output.py`,
`tests/security/test_four_rails.py`.
