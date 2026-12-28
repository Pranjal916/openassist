-- A conversation that can fork, and a record that proves it forked.
--
-- `@assistant-ui/react` was adopted with a written justification: the trigger
-- was "the day chat grows branching, attachments, or edit-and-regenerate", and the owner
-- asked for exactly that. The library shipped; the capabilities it was adopted FOR did
-- not. This is the schema half of paying that rent.
--
-- WHY A TREE AND NOT A `superseded` FLAG. A flag answers "is this row still shown"; it
-- cannot answer "what were the alternatives, and which one am I looking at". A branch
-- picker needs siblings, and siblings are a parent — so the parent is the column, and
-- "what is shown" becomes a walk from the head rather than a second fact that can
-- disagree with the first.
--
-- THE HONEST LIMIT, recorded here because the schema is where someone will look for it:
-- **this forks the RECORD, not the cloud model's memory.** The `claude` CLI owns the
-- conversation on the cloud path and `--resume` is forward-only — there is no way to
-- resume it at a message boundary. So an edited turn is re-asked FORWARD, with a
-- preamble telling the model which of its earlier turns no longer counts (see
-- `core/sessions.py::supersede_preamble`). The LOCAL adapter forks for real, because
-- `history()` is ours and walks the head path; `tests/sessions/test_branching.py` drives both
-- directions and the asymmetry is deliberate rather than an oversight.

-- The message this one follows. NULL for the first message of a conversation — and, on
-- rows written before this migration, filled below by the backfill.
--
-- ON DELETE SET NULL rather than CASCADE: `messages` already cascades from `sessions`,
-- and a cascade here would mean deleting one message silently deleted every message that
-- came after it. A conversation is not a linked list you can cut in half by accident.
ALTER TABLE messages ADD COLUMN parent_id INTEGER REFERENCES messages(id) ON DELETE SET NULL;

-- The message this one was written to REPLACE, when it was. This is the column the
-- gate is about — "the store row, not the screen, proves the fork" — because an edit that
-- leaves no trace of having been an edit is indistinguishable on disk from someone simply
-- asking a second question, and the two are different facts about what happened.
--
-- NULL on an ordinary turn, which is almost all of them.
ALTER TABLE messages ADD COLUMN replaces_id INTEGER REFERENCES messages(id) ON DELETE SET NULL;

-- Which tip of the tree the conversation is currently looking at. NULL means "the last
-- message by seq", which is what every conversation written before this migration means
-- and what a conversation that has never forked will always mean.
ALTER TABLE sessions ADD COLUMN head_id INTEGER REFERENCES messages(id) ON DELETE SET NULL;

-- Siblings are looked up by parent on every render of a forked conversation.
CREATE INDEX idx_messages_parent ON messages (parent_id);

-- THE BACKFILL. Every existing conversation is a straight line, so its parent chain is
-- exactly its seq order and its head is its last message. Doing this here rather than
-- lazily at read time is what lets `head_path` be one recursive walk with no "or fall back
-- to seq if this is an old row" branch running in production forever.
--
-- Correlated subquery per row rather than a window function: this table is small (a
-- conversation is capped at 500 messages by `messages_of`), the index on
-- (session_id, seq) makes each lookup a probe, and it runs exactly once.
UPDATE messages SET parent_id = (
  SELECT m2.id FROM messages m2
   WHERE m2.session_id = messages.session_id AND m2.seq < messages.seq
   ORDER BY m2.seq DESC LIMIT 1)
 WHERE parent_id IS NULL;

UPDATE sessions SET head_id = (
  SELECT m.id FROM messages m
   WHERE m.session_id = sessions.id
   ORDER BY m.seq DESC LIMIT 1)
 WHERE head_id IS NULL;
