-- One compaction pass's record, filed against the model_call span it made room for
-- (additive, no contract bump).
--
-- A SIDE TABLE FOR THE SAME REASON `085_tool_outputs.sql` IS ONE: `events` is the hot table
-- behind every ledger query, and `core/context/compaction.CompactionRecord` is an open, still
-- growing JSON object (summariser fields are still being added to it) that this table
-- must never enumerate into columns. Written by the sink from `Event.compaction`, the same
-- "not a column" seam `says` and `tool_input` already use; read by `core/reads/trace.py`'s
-- `steps_of`, which folds it onto the `model_call` step it rides, the way `tool_outputs`
-- folds onto its `tool_call` row.
--
-- `span_id PRIMARY KEY` ALONE, unlike `tool_outputs`/`tool_inputs` (088): those are keyed by
-- the MODEL's own call id, which a local server can echo back unchanged on a different run
-- ("call_0") — the collision 088 fixed. A `model_call` span here is always
-- `core.types.new_id()` (a fresh uuid4), minted once by this codebase for exactly this one
-- event and never echoed by a provider, so no two runs can ever produce the same one — the
-- `trace_id` index below is for the read's `WHERE`, not for uniqueness.
--
-- ONE ROW PER SPAN, so a pass with no following call keeps its record on whichever
-- `model_call` event the loop's `_terminal` synthesises for the run's own end (`core/
-- adapters/loop.py`'s `_attach_compaction`), and two passes that land on the same call
-- (the reactive retry, forced right after a proactive one) keep the one closest to it —
-- `INSERT OR REPLACE`, this table's own last-one-wins rule (`tool_outputs`/`tool_inputs`
-- keep every row instead, migration 094).

CREATE TABLE IF NOT EXISTS compaction_records (
    span_id TEXT PRIMARY KEY,               -- the model_call event's span it rides on
    trace_id TEXT NOT NULL,
    record TEXT NOT NULL                    -- CompactionRecord, as JSON; an open object, never enumerated here
);
CREATE INDEX IF NOT EXISTS compaction_records_trace ON compaction_records (trace_id);
