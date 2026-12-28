-- Episodic memory stops being write-only: a text index over the conversation, and the
-- namespace column that makes reading it safe.
--
-- Every turn has been durable since 007_sessions_and_messages and none of it has ever been
-- searchable. "What did we decide last Tuesday" is answerable out of the notes only if
-- somebody happened to write a note; the conversation that decided it was recorded, kept,
-- costed, traced — and unreachable.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).
--
-- --------------------------------------------------------------- the namespace column
--
-- `notes.ns` is a real column precisely so every query can carry `WHERE ns = ?` in SQL
-- instead of in a caller's memory — core/memory/index.py calls that "the line of code
-- where that is either true or a lie". Messages had nowhere to put the same fact.
--
-- Deriving it at read time was the first design and it does not survive contact with the
-- schema. `sessions.ns` is nullable BY DESIGN ("NULL = let the router decide per turn"),
-- so a conversation does not always know its own namespace, and two turns of one
-- conversation can legitimately be routed to two different brains. A read-time join
-- through `runs` answers for assistant turns, which carry `trace_id`, and answers nothing
-- for the question that prompted them.
--
-- So the namespace is RECORDED on the turn, and "we do not know" stays a real state:
-- NULL. An unlabelled row is searchable by nobody — `core/memory/episodic.py` filters on
-- equality and equality with NULL is never true. That is the fail-closed direction. The
-- alternative, letting an unknown row answer whoever asked, would make the first
-- unlabelled turn a cross-brain leak, which is the one failure this column exists to
-- make impossible rather than unlikely.
ALTER TABLE messages ADD COLUMN ns TEXT;

CREATE INDEX IF NOT EXISTS idx_messages_ns ON messages(ns);

-- ------------------------------------------------------------------- the backfill
--
-- Three passes, in descending order of how directly each one knows the answer. Every one
-- of them can decline: a row no pass can label keeps its NULL, and stays out of every
-- search. None of these is a guess dressed as a fact.
--
-- PASS 1 — the run that produced the turn. `runs.ns` is NOT NULL, and an assistant turn
-- names its run in `trace_id`. This is not an inference; it is the namespace the run
-- actually executed in, read off the row that executed it.
UPDATE messages
   SET ns = (SELECT r.ns FROM runs r WHERE r.trace_id = messages.trace_id)
 WHERE ns IS NULL
   AND trace_id IS NOT NULL
   AND EXISTS (SELECT 1 FROM runs r WHERE r.trace_id = messages.trace_id);

-- PASS 2 — the conversation's own declared namespace. When `sessions.ns` is set, the
-- router was never consulted: every turn of that conversation belongs to that brain by
-- construction. When it is NULL this pass writes nothing, which is the whole reason the
-- column is nullable.
UPDATE messages
   SET ns = (SELECT s.ns FROM sessions s WHERE s.id = messages.session_id)
 WHERE ns IS NULL
   AND (SELECT s.ns FROM sessions s WHERE s.id = messages.session_id) IS NOT NULL;

-- PASS 3 — the question, from the answer. A user turn carries no `trace_id`; the
-- assistant turn that replies to it does, and points back through `parent_id`. So a
-- question inherits the namespace of the answer it received.
--
-- `COUNT(DISTINCT c.ns) = 1` IS THE POINT OF THIS PASS, not defensive padding. A message
-- can have several children — that is what a fork IS (048_branches), and re-asking a
-- question in a different brain is the ordinary way to produce one. Two children in two
-- namespaces means this question belongs to both and the aggregate returns NULL, so the
-- row stays unlabelled and unsearchable rather than being filed under whichever answer
-- the planner reached first.
--
-- `role = 'assistant'` says the rule out loud: a question belongs to the brain that ANSWERED
-- it, and a re-asked question is a different question rather than a disagreement about this
-- one. Its absence was a real divergence on the WRITE path, where the recompute runs again
-- on every insert and does see siblings that later answers have placed — driven, a question
-- exactly one brain had answered went to NULL when a third re-ask arrived.
--
-- HERE it changes no result, and saying so is the point rather than implying otherwise: a
-- child always has a higher rowid than its parent, so a single pass has not yet placed any
-- user sibling by the time it scans the parent, whichever order it scans in. What the clause
-- buys is that this statement and `core/shell/sessions.append`'s are the same rule written
-- the same way — the property both files claim, and the one that stopped being true twice
-- when they were merely equivalent-looking.
--
-- `trace_id IS NULL` is redundant here — pass 1 already placed everything with a run — and
-- it is written anyway so this statement is character for character the one
-- `core/shell/sessions.append` runs for a single row. The two drifting apart is not
-- hypothetical: they were different rules for one commit each, in both directions, and the
-- symptom is a conversation that is searchable or invisible depending only on whether it
-- predates the schema.
UPDATE messages
   SET ns = (SELECT c.ns
               FROM messages c
              WHERE c.parent_id = messages.id AND c.ns IS NOT NULL
                AND c.role = 'assistant'
              GROUP BY c.parent_id
             HAVING COUNT(DISTINCT c.ns) = 1)
 WHERE ns IS NULL AND trace_id IS NULL;

-- ------------------------------------------------------------------- the index
--
-- FTS5 external-content over `messages`, the same shape 004 gave `notes` and 023 carried
-- forward: the text is not duplicated, the index points back at the row, and the two
-- cannot drift into disagreeing about what was said.
--
-- `ns` IS DELIBERATELY NOT A COLUMN HERE, which is where this departs from `notes_fts2`.
-- An UNINDEXED copy inside the index buys no filtering — FTS5 cannot narrow a MATCH by
-- one — so it would be a second home for the isolation key that three triggers have to
-- keep true, and a namespace that is right in one copy and stale in the other is exactly
-- the bug the column was added to prevent. The reader joins `messages` and filters there,
-- one copy, one WHERE clause.
--
-- ROLE IS NOT FILTERED HERE EITHER, and that one is a trap worth naming. A `WHEN
-- new.role IN ('user','assistant')` clause on the triggers would keep system plumbing out
-- of the index — and `'rebuild'` below reads the content table whole, with no idea the
-- triggers had an opinion. The index would then hold one population after a write and a
-- different one after a rebuild, and a rebuild is advertised as the repair. So everything
-- is indexed and `core/memory/episodic.py` filters role in its query, where the two paths
-- cannot disagree.
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
  content,
  content='messages', content_rowid='id',
  tokenize='porter unicode61'
);

-- Triggers rather than application code, for 004's reason: a write path that forgets to
-- update the index cannot exist if no write path is asked to.
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts (rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts (messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
  INSERT INTO messages_fts (messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
  INSERT INTO messages_fts (rowid, content) VALUES (new.id, new.content);
END;

-- The one-shot backfill of the index itself. `'rebuild'` discards and re-derives from the
-- content table, so it is idempotent by construction and is also the repair verb a person
-- reaches for later (`core/memory/episodic.py:reindex`) — the same statement in both
-- places rather than two spellings of one intention.
--
-- It runs AFTER the triggers exist, which costs nothing and keeps the file readable in one
-- direction: by the time anything can write, the index is both current and maintained.
INSERT INTO messages_fts (messages_fts) VALUES ('rebuild');
