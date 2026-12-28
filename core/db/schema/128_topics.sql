-- Topics: the groups the Chats pane's Topics view sorts conversations into.
--
-- A topic is a name for a group of conversations, given by the nightly job or by the owner. The name is kept across runs: a topic the owner
-- renamed (`named_by` = 'owner') keeps it when the job runs again, and a conversation the owner filed by hand (`filed_by` = 'owner') stays
-- where they put it. A merge leaves the topic folded in as a row naming the one it went into (`merged_into`), so a conversation the next
-- run files under the old name lands under the new one. Live topics have unique names, ignoring case: renaming a topic to a name another
-- one has is a merge, and the store says so rather than keeping two.
--
-- Not derived: the job proposes the groups, and what the owner did to them is the owner's, so there is no rebuilding this from the
-- conversations. Removing a conversation removes its filing and leaves the topic, which may now be empty.

CREATE TABLE IF NOT EXISTS topics (
  id          TEXT PRIMARY KEY,                -- uuid hex
  name        TEXT NOT NULL CHECK (length(trim(name)) > 0),
  named_by    TEXT NOT NULL DEFAULT 'job' CHECK (named_by IN ('job', 'owner')),
  merged_into TEXT REFERENCES topics(id),      -- NULL while the topic is live
  created_ms  INTEGER NOT NULL,
  updated_ms  INTEGER NOT NULL,
  CHECK (merged_into IS NULL OR merged_into != id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_topics_live_name ON topics (name COLLATE NOCASE) WHERE merged_into IS NULL;

CREATE TABLE IF NOT EXISTS session_topics (
  session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,   -- a conversation is in at most one topic
  topic_id   TEXT NOT NULL REFERENCES topics(id),
  filed_by   TEXT NOT NULL DEFAULT 'job' CHECK (filed_by IN ('job', 'owner')),
  filed_ms   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_topics_topic ON session_topics (topic_id);
