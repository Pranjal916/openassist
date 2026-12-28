# core.jobs.goals

The strip on Today: what the owner is working toward, and what might be worth a look. One flat package: no second store or process sits behind it.
Each module's docstring says its job.

- A **goal** is a title the owner gave and the conversations that work toward it. Only the owner makes, finishes or
  drops one. It draws no progress bar: nothing records a step as done, so a bar would be a guess.
- An **idea** is one suggestion the nightly job filed: a title, a line of why and an address inside the app. It
  holds no tool, argument or grant; a tap only goes there (W12: the proactivity dial never lifts an Ask).
- **The model never writes an address** (`ideas.py`): code lists the places an idea may lead under keys, the
  model answers with a key, and the database refuses an `href` that is not inside the app (migration 129).
- The model is reached only through `nightly.Asker`, answered by `core/jobs/ideas.py`, so this package reaches no
  model; a failure is said by the exception's type, never its text.
- The night (`nightly.py`) runs only when `assistant.proactivity` is Balanced or Proactive; ideas come off after
  three days, and an empty answer is a good one.
- A store that cannot be read is `StoreError` (`store.py`), never an empty strip.

Job: `core/jobs/ideas.py` (`ideas` in `config/schedule.json`, principal `job:ideas`). Routes: `core/api/v1/goals.py`.
Tests: `tests/goals/`, `tests/api/test_goals_route.py`, `tests/db/test_topics_goals_schema.py`.
