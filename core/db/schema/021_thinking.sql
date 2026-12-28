-- The reasoning we were already paying for, kept.
--
-- The stream parser branched on `tool_use` and `text` and had no other arm, so a
-- `thinking` block fell off the end of the loop. Token accounting still counted it: with
-- the opus floor and `--effort high`, every deep turn since has been buying
-- reasoning that the parser could not see, the chat could not render and the ledger could
-- not attribute. The goal of this series is "show me the work" — this is the
-- table that makes that possible.
--
-- WHY NOT A COLUMN ON `events`. CLAUDE.md pins the event schema and 012_operations.sql states
-- the rule in one line: "events stays at exactly 20 columns." It is also the hot table —
-- every ledger query, the multiplier, the trace tree — and a multi-kilobyte TEXT column
-- present on one row kind in a hundred would be paid for by every one of those reads.
-- A thinking block is not a metered event; it is the text BEHIND one. So it lives beside
-- the event and joins to it by span_id, which is the same join the gateway's audit lines
-- already use.
--
-- `span_id` is the ASSISTANT TURN's span, not a span of its own: a turn may emit several
-- thinking blocks before it speaks or calls a tool, and they are one thought in sequence.
-- `seq` preserves that order, because arrival order is the only order there is.

CREATE TABLE IF NOT EXISTS thinking (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  trace_id   TEXT    NOT NULL,
  span_id    TEXT    NOT NULL,          -- the assistant turn this reasoning belongs to
  seq        INTEGER NOT NULL DEFAULT 0,-- order within that turn
  ts         INTEGER NOT NULL,
  text       TEXT    NOT NULL,
  UNIQUE (span_id, seq)
);

-- The run detail view asks "what did this run think?" exactly once per page. Indexed on
-- the trace so that query never walks the table, and so a run with no thinking costs an
-- index probe rather than a scan.
CREATE INDEX IF NOT EXISTS idx_thinking_trace ON thinking(trace_id);
