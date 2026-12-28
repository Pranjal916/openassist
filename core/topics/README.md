# core.topics

The named groups the Chats pane's Topics view sorts conversations into. The nightly job proposes them with the jobs'
model; what the owner does to them (a rename, a filing) is the owner's and survives every later run. Strictly
layered, like `core.spaces`. Each module's docstring says its job.

- **Only conversations in no topic are asked about** (`app/sort.py`), so the owner's names and filings are never
  put to the model again.
- **The answer is read closed** (`domain/sorting.py`): only ids the model was shown, each once, at most 12 topics; a
  name is one printable line of at most 60 characters.
- The model is reached only through `ports.Grouper`, answered by `core/jobs/topics.py`; a failure is said by the
  exception's type, never its text (it can echo the titles).
- Live names are unique ignoring case (`NameTakenError`); a store that cannot be read is `StoreError`, never an
  empty list.

Job: `core/jobs/topics.py` (`topics` in `config/schedule.json`, principal `job:topics`). Routes: `core/api/v1/topics.py`.
Tests: `tests/topics/`, `tests/api/test_topics_route.py`, `tests/db/test_topics_goals_schema.py`.
