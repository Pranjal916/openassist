-- Which conversation a chat on a channel (Discord first) is filed under: one row per session key (`core/channels/domain/session_key.py`): a DM's
-- key points at its current conversation and `/new` repoints it; a thread's points at its conversation for the thread's life. Written by the
-- console's pump alone (`core/channels/adapters/threads.py`). A row is a pointer, never the owner's words: what the owner typed reaches a turn only from
-- the pump's memory. It goes with its conversation.
CREATE TABLE IF NOT EXISTS channel_threads (
  key        TEXT PRIMARY KEY CHECK (key != ''),
  platform   TEXT NOT NULL CHECK (platform != ''),
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  filed_ms   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_channel_threads_session ON channel_threads(session_id);
