# core.reads

Read-side queries over the event store, one module per subject. Deliberately separate from
every writer — SQLite is single-writer, and a reader that can accidentally write can block
the loop. Does not own a screen's rendering of what it returns (`core.surfaces` does).

- `push.py` — the SSE revision keys: an opaque version string per resource
- `runs.py` — run listings and the per-run tree, costs rolled up, events nested
- `trace.py` — the per-turn trace: one ordered, versioned list of steps
- `citations.py` — a run's sources: the tool results its answer may cite as `[n]`, numbered as the loop numbered them
- `conversation.py` — a conversation's head path as turns, each with its run, cards and totals
- `charts.py` — the ledger read, served from `core.eval.ledger`'s compute
- `overview.py` — the Overview's live map: spans since a cursor, runs, the day's facts, joined to the gateway's audit lines handed in
- `overview_walls.py` — what crossed the walls: the rooms' smokescreen rows and hostd's forwards joined to the spans, the walls' day marks and what the day reached
- `overview_rev.py` — the `live` revision: the bus's live topics, which no stored row says
- `waiting.py` — what waits on the owner that is no card: the runs held at their plan, and the plan card's fields for one run
- `schedule.py` — the clock, the queue, and what waits on a human
- `subagents.py` — a turn and the background tasks it started, as one read
- `occurrence_cost.py` / `taskcost.py` — what one job occurrence or one task cost
- `contributed.py` — what a contributed surface may add to the live push

**Tests:** `tests/loop/test_trace.py`, `tests/loop/test_runbus.py`, `tests/reads/test_job_cards.py`, `tests/reads/test_conversation_trace.py`, `tests/reads/test_overview.py`, `tests/reads/test_overview_walls.py`, `tests/reads/test_overview_rev.py`.

**Longer narrative:** none dedicated.
