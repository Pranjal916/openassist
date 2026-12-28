"""What ran and what it cost — the read the product makes of its own history.

`ledger.py` is the cost read — what ran in a window, what it cost, where the tokens went,
per model — and it backs `GET /api/v1/ledger`. It reads the `events` and `runs` tables
and never writes to them; the writers are `core.cost`'s metering and the migrations that own the
columns. Does not own a run's own record (`core.runs`) or the raw event rows (`core.db`).
"""

__all__ = ["ledger"]
