-- `tool_outputs` and `tool_inputs` keyed by the run AND the call, not the call alone.
--
-- `span_id` is the MODEL's call id, and nothing makes it unique across runs: a local server
-- numbers the calls in each reply (`call_0`). The sink writes `INSERT OR REPLACE`, so on a key
-- of `span_id` alone a later run reusing an id takes an earlier run's row, `trace_id` and all.
-- Keyed by `(trace_id, span_id)` the replace is scoped to one run, where the one duplicate it
-- absorbs is a paused call re-emitted by its resumed leg (`core/reads/trace.py` gives the
-- output to the later row).
--
-- A row already overwritten before this migration cannot be recovered.
--
-- SQLite cannot change a primary key in place, so each table is rebuilt: create, copy, drop,
-- rename. The columns are 085's and 086's, unchanged, so an older binary still reads and
-- writes both tables by name. The primary key's own index leads with `trace_id`, which is
-- every reader's `WHERE`, so the separate `*_trace` indexes go with the old tables.

CREATE TABLE tool_outputs_by_trace (
    span_id TEXT NOT NULL,                  -- the tool_call event's span, the model's call id
    trace_id TEXT NOT NULL,
    output TEXT NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);
INSERT INTO tool_outputs_by_trace (span_id, trace_id, output)
    SELECT span_id, trace_id, output FROM tool_outputs;
DROP TABLE tool_outputs;
ALTER TABLE tool_outputs_by_trace RENAME TO tool_outputs;

CREATE TABLE tool_inputs_by_trace (
    span_id TEXT NOT NULL,                  -- the tool_call event's span, the model's call id
    trace_id TEXT NOT NULL,
    input TEXT NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);
INSERT INTO tool_inputs_by_trace (span_id, trace_id, input)
    SELECT span_id, trace_id, input FROM tool_inputs;
DROP TABLE tool_inputs;
ALTER TABLE tool_inputs_by_trace RENAME TO tool_inputs;
