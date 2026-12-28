-- Where a forked conversation came from: the conversation, and the message its history stops at.
--
-- A fork is a new conversation holding a copy of the parent's head path up to and including `forked_at_message` (a message of the parent).
-- Both columns are plain values, not references: removing the parent leaves the fork as it was, with nothing to say it had a parent, and a
-- fork of a fork names only its immediate parent. NULL on every conversation that was not made by a fork. The fork starts under the parent's
-- posture and takes none of its grants (the sentinel is told at `POST /sessions/{id}/fork`).
ALTER TABLE sessions ADD COLUMN forked_from TEXT;
ALTER TABLE sessions ADD COLUMN forked_at_message INTEGER;
CREATE INDEX IF NOT EXISTS idx_sessions_forked_from ON sessions (forked_from);
