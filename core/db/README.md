# core.db

The one SQLite database: its schema, its migrations, and the connections onto it. Every
other package reads and writes through here but keeps its own vocabulary — this package
does not know what a row means.

- `migrate.py` — the schema, numbered migrations, and the writable/read-only connection helpers
- `events.py` — the observability seam: where events go to be persisted
- `otlp_mirror.py` — the opt-in, cursor-tailed OTLP export of committed events (`obs_cursor`)
- `run_stop.py` — what a stopped run's row and cards say
- `tool_input.py` — a tool call's own arguments, kept safe beside its row

**Tests:** `tests/db/test_migrations.py`; nearly every other test touches this package through
the `db` fixture in `tests/conftest.py`.

**Longer narrative:** none dedicated.
