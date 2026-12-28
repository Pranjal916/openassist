-- WHAT A TOOL WAS ASKED TO RUN WITH, KEPT — the decision that
-- overturns `075_event_input_summary.sql`'s "the raw arguments never leave the room": a
-- capped, redacted one-line SUMMARY was on the record and the arguments that produced it
-- were not, so a reopened call could be named ("Bash ran") without ever being read back.
--
-- A SIDE TABLE FOR THE SAME REASON `085_tool_outputs.sql` IS ONE: `events` is the hot table
-- behind every ledger query, and a call's own arguments can run to kilobytes on the one row
-- kind in a hundred that carries them. Written by the sink (`core/db/events.py`) from
-- `Event.tool_input`; read by `GET /api/v1/runs/{trace_id}` and carried on the live `span`
-- frame in the same shape, so a turn watched live and the same turn reopened agree.
--
-- WHAT IS EXCLUDED, on purpose, before this ever reaches a row: a `text` or `content`
-- argument — a note's body, a drafted message — is stored as `{"len": N, "sha256": "…"}`
-- rather than itself. The model's own words already ride the record once, as the answer or
-- the note they became; a second full copy beside the tool row would double what keeping a
-- turn's words costs for a value nobody needs verbatim to know what ran, and the digest still
-- lets a reader confirm which draft a later note matches. Redacted (`core/util/redact`, plus
-- the cell's own bearer values) and capped (`core/db/tool_input.cap_input`) before the row is
-- written — a value long or shaped enough to be a secret gets no pass here; an output is
-- neither redacted nor capped in the record (`core/db/tool_input.py`).
--
-- THE BACKFILL IS IMPOSSIBLE, for the same reason `075`'s is: `Event.tool_input` was never
-- durable before this migration, so a row written before it has nothing to recover and
-- `input` reads NULL there and always will — the API tells that apart from "the call carried
-- no arguments" rather than drawing both as blank.
--
-- ADDITIVE, like every migration here, so a revert stays a checkout: a previous release
-- opened against this database selects its columns by name and never sees this table.

CREATE TABLE IF NOT EXISTS tool_inputs (
    span_id TEXT PRIMARY KEY,               -- the tool_call event's span, the model's call id
    trace_id TEXT NOT NULL,
    input TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tool_inputs_trace ON tool_inputs (trace_id);
