-- THE WORDS OF A MODEL CALL, KEPT WHEN THE OWNER CHOSE TO KEEP THEM and for as long as they
-- chose (`retention.days`, Settings > Advanced). Off is the default and writes nothing, so a
-- trace of such a turn keeps its sizes and token counts and not the words.
--
-- A SIDE TABLE KEYED BY THE EVENT'S OWN ROW, for the reason `tool_outputs` is one: `events` is
-- the hot table behind every ledger query and a prompt runs to kilobytes. Written by the sink
-- (`core/db/call_text.py`) from `Event.call_text` on a `model_call`; read by `core/reads/trace.py`.
-- `system` is the composed system prompt, `request` the rest of the messages as JSON, `response`
-- the model's text. All three are redacted on the way in, the way a tool's arguments are.
--
-- THE PRUNE LEAVES THE ROW AND EMPTIES IT (`pruned_ms` set, the three text columns NULL), so a
-- trace can say "text no longer kept" for a turn whose words went, and say "retention off" for a
-- turn that never had any: a deleted row could not tell the two apart.
--
-- ADDITIVE: a previous release opened against this database never reads this table.

CREATE TABLE IF NOT EXISTS call_text (
    event_id  INTEGER PRIMARY KEY,         -- the model_call event this text belongs to
    trace_id  TEXT NOT NULL,
    ts        INTEGER NOT NULL,            -- when the call was made, ms; the prune's clock
    system    TEXT,
    request   TEXT,
    response  TEXT,
    pruned_ms INTEGER                      -- when the prune emptied it; NULL while kept
);
CREATE INDEX IF NOT EXISTS call_text_trace ON call_text (trace_id);
CREATE INDEX IF NOT EXISTS call_text_ts ON call_text (ts);
