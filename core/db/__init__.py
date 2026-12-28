"""The one SQLite database: its schema, its migrations, and the connections onto it.

`migrate.py` owns the schema and connection helpers; `events.py` the event table; `run_stop.py` and
`tool_input.py` two row shapes a run writes; `backup/` the owner's sealed backups; `update.py` the copy `./install.sh update` takes and puts back. Does not own what a row
means: other packages read and write through here but keep their own vocabulary."""

__all__ = ["backup", "call_text", "events", "migrate", "otlp_mirror", "run_stop", "tool_input", "update"]
