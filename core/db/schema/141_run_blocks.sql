-- ONE ORDERED TRANSCRIPT PER CONVERSATION. Every message a run appends (the question as the model was sent it, each reply with its tool calls, each tool result, a message the
-- owner steered in, the closing answer or the marker that closes a failed turn) is a row here, in ONE sequence for the conversation, as provider-neutral blocks of typed parts
-- (`core/sessions/blocks.py`). The next run of the conversation is handed it, so it sees what the last one did and begins with the bytes the last one ended on.
--
-- Owner: the loop writes a block as it appends the message (`core/agent/events.py`); `sessions.history_without` reads the conversation back. `anchor_id` is the question's `messages`
-- row, which is how a replay on one branch of the conversation finds its runs. A compaction is written as a `snapshot`: the compacted conversation as a group of blocks sharing an
-- `epoch` (the sequence number of the first), and a replay starts from the newest on its branch. Retention: it lives and dies with its conversation (`sessions.delete`); a block is
-- never edited. Footprint: one row per message of a run, the size of the tool outputs the model read (the per-iteration `checkpoints` already hold them whole).
CREATE TABLE IF NOT EXISTS run_blocks (
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  seq        INTEGER NOT NULL,
  trace_id   TEXT NOT NULL,
  anchor_id  INTEGER NOT NULL,
  kind       TEXT NOT NULL DEFAULT 'message',
  epoch      INTEGER,
  block      TEXT NOT NULL,
  PRIMARY KEY (session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_run_blocks_anchor ON run_blocks (session_id, anchor_id);
CREATE INDEX IF NOT EXISTS idx_run_blocks_run ON run_blocks (trace_id);
