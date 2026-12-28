-- `tool_outputs` and `tool_inputs` keyed by the run AND the writing event, not the call id.
--
-- 088 scoped the key to `(trace_id, span_id)`, which absorbs the one duplicate a paused call's
-- own resumed execution produces (the pause, then its resume, both under one id). It does not
-- absorb two GENUINELY DIFFERENT calls sharing that id: a local server numbers each reply's
-- calls from `call_0`, so a resumed leg's first reply re-mints an id an earlier leg already
-- used on the SAME trace. The sink's `INSERT OR REPLACE` then destroyed the earlier call's row
-- outright, and the reader showed its step with the later call's input and no output at all.
--
-- Keyed by `(trace_id, event_id)` — the `events` row the write rides on, always fresh — every
-- physical write keeps its own row: a collision can no longer erase anything, and 088's
-- pairing keeps working for free, because a call's pause and its own resumed execution are
-- still two distinct event rows, each answering only for itself.
--
-- Backfill credits a pre-migration row to the `tool_call` event it was written for. Outputs
-- go to the LATEST matching event (`MAX(e.id)`), the same row the pre-094 reader already
-- credited within a trace. Inputs get one row PER matching event, because the pre-094 reader
-- handed the one kept input string to every row sharing that call's id — this is what keeps
-- that same display true without a second migration touching the readers' history. A row with
-- no matching event at all (there should be none day-to-day; a defensive guard, not an
-- expected path) gets its own negative rowid, so two orphans can never collide on the new key.
--
-- SQLite cannot change a primary key in place, so each table is rebuilt: create, copy, drop,
-- rename. `span_id` stays a plain column — still read and grouped by elsewhere — so an older
-- binary still reads both tables by name, but its writes fail on the NOT NULL `event_id`, so
-- rolling back past 094 means rebuilding the tables.

CREATE TABLE tool_outputs_by_event (
    event_id INTEGER NOT NULL,              -- the tool_call event this output belongs to
    span_id TEXT NOT NULL,                  -- the model's call id, kept for readers that
                                             -- still group or join by it
    trace_id TEXT NOT NULL,
    output TEXT NOT NULL,
    PRIMARY KEY (trace_id, event_id)
);
INSERT INTO tool_outputs_by_event (event_id, span_id, trace_id, output)
    SELECT COALESCE(
               (SELECT MAX(e.id) FROM events e
                WHERE e.trace_id = old.trace_id AND e.span_id = old.span_id
                  AND e.kind = 'tool_call'),
               -old.rowid
           ), old.span_id, old.trace_id, old.output
    FROM tool_outputs old;
DROP TABLE tool_outputs;
ALTER TABLE tool_outputs_by_event RENAME TO tool_outputs;

CREATE TABLE tool_inputs_by_event (
    event_id INTEGER NOT NULL,
    span_id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    input TEXT NOT NULL,
    PRIMARY KEY (trace_id, event_id)
);
INSERT INTO tool_inputs_by_event (event_id, span_id, trace_id, input)
    SELECT e.id, old.span_id, old.trace_id, old.input
    FROM tool_inputs old
    JOIN events e ON e.trace_id = old.trace_id AND e.span_id = old.span_id
                 AND e.kind = 'tool_call';
INSERT INTO tool_inputs_by_event (event_id, span_id, trace_id, input)
    SELECT -old.rowid, old.span_id, old.trace_id, old.input
    FROM tool_inputs old
    WHERE NOT EXISTS (
        SELECT 1 FROM events e WHERE e.trace_id = old.trace_id AND e.span_id = old.span_id
                                  AND e.kind = 'tool_call');
DROP TABLE tool_inputs;
ALTER TABLE tool_inputs_by_event RENAME TO tool_inputs;
