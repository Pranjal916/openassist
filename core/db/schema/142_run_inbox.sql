-- THE WAY IN FOR A MESSAGE WHILE A RUN IS GOING. The owner's message to a running turn is a row here, read by the loop at its next step
-- boundary (`core/runs/inbox.py`), so it joins the SAME run instead of becoming a second one that waits on a lock.
--
-- Owner: the door writes a row (`inbox.post`), the loop takes it (`inbox.take`); the loop closes the inbox with a compare-and-swap that fails
-- while an untaken row exists, and the door inserts only where the run is `running` and the inbox is open, so a message is taken by the run or
-- starts a new one and is never lost between the two. `message_id` is the thread row the owner sees for it; `client_msg_id` makes a retry from
-- a flaky client one row (across the whole conversation, so a retry after the run ended is still that message); `trusted` is whether the sentinel confirmed the
-- words as the owner's when the door took them, kept so a retry answers what the first did. Retention: with its conversation (`sessions.delete`); a taken row is history.
CREATE TABLE IF NOT EXISTS run_inbox (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  trace_id      TEXT NOT NULL,
  session_id    TEXT NOT NULL,
  message_id    INTEGER,
  client_msg_id TEXT,
  text          TEXT NOT NULL,
  created_ms    INTEGER NOT NULL,
  taken_ms      INTEGER,
  trusted       INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_run_inbox_run ON run_inbox (trace_id, taken_ms);
CREATE UNIQUE INDEX IF NOT EXISTS idx_run_inbox_client ON run_inbox (trace_id, client_msg_id) WHERE client_msg_id IS NOT NULL;
ALTER TABLE runs ADD COLUMN inbox_closed_ms INTEGER;
