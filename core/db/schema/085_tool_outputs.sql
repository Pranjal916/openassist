-- What a tool gave back, as the model saw it, one row per `tool_call` span that carried any.
-- A side table for the reason `thinking` is one: `events` is the hot table behind every ledger
-- query, and a multi-kilobyte TEXT present on one row kind in a hundred would be paid for by
-- all of them. Written by the sink (core/db/events.py) from `Event.says`, as each source capped
-- it (`core/db/tool_input.py` says which); read by GET /api/v1/runs/{trace_id}.
-- Untrusted text: data on a row, never interpreted. Kept as long as the run's own rows are.
CREATE TABLE IF NOT EXISTS tool_outputs (
    span_id TEXT PRIMARY KEY,               -- the tool_call event's span, the model's call id
    trace_id TEXT NOT NULL,
    output TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tool_outputs_trace ON tool_outputs (trace_id);
