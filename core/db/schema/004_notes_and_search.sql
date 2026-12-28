-- Multi-brain memory, durable resume, and what a run was actually given.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).

-- ---------------------------------------------------------------- memory
--
-- Markdown under data/brains/<ns>/ stays the SOURCE OF TRUTH. This table is the
-- retrieval INDEX built over it, and it is disposable — `openassist memory reindex`
-- rebuilds it from the files. Never edit a note here; edit the markdown.
--
-- `ns` is a real column and every query filters on it in SQL. Namespace isolation
-- that lives in application convention is isolation that leaks the first time
-- someone forgets a WHERE clause.
CREATE TABLE IF NOT EXISTS notes (
  id          INTEGER PRIMARY KEY,
  ns          TEXT NOT NULL,
  path        TEXT NOT NULL,          -- relative to the namespace's brain dir
  title       TEXT,
  body        TEXT NOT NULL,
  sha256      TEXT NOT NULL,          -- lets reindex skip unchanged files
  bytes       INTEGER NOT NULL DEFAULT 0,
  created_ts  INTEGER,                -- from frontmatter when present
  indexed_ts  INTEGER NOT NULL,
  UNIQUE (ns, path)
);

CREATE INDEX IF NOT EXISTS idx_notes_ns ON notes(ns);

-- FTS5 external-content table over `notes`. External content means the text is not
-- duplicated: the index points back at the row, so the two cannot drift apart.
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
  title, body, ns UNINDEXED,
  content='notes', content_rowid='id',
  tokenize='porter unicode61'
);

-- Keep the index in step with the table. Triggers rather than application code, so
-- a write path that forgets to update the index cannot exist.
CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
  INSERT INTO notes_fts (rowid, title, body, ns) VALUES (new.id, new.title, new.body, new.ns);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
  INSERT INTO notes_fts (notes_fts, rowid, title, body, ns)
  VALUES ('delete', old.id, old.title, old.body, old.ns);
END;
CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
  INSERT INTO notes_fts (notes_fts, rowid, title, body, ns)
  VALUES ('delete', old.id, old.title, old.body, old.ns);
  INSERT INTO notes_fts (rowid, title, body, ns) VALUES (new.id, new.title, new.body, new.ns);
END;

-- ------------------------------------------------------- durability -----
--
-- Event-log replay is the primitive this design asks for, but events carry cost and shape,
-- not conversation text. The local loop owns its message list, so that list is what
-- has to survive a crash. Appended per turn, replayed on resume.
--
-- SQLite rather than a fourth append-only file: `core` is already the single writer
--, it is transactional with the events written in the same breath, and the
-- dashboard can read it without learning another format.
CREATE TABLE IF NOT EXISTS checkpoints (
  id          INTEGER PRIMARY KEY,
  trace_id    TEXT NOT NULL,
  seq         INTEGER NOT NULL,       -- monotonic within a run
  kind        TEXT NOT NULL,          -- messages | tool_result | compaction | note
  payload     TEXT NOT NULL,          -- JSON
  ts          INTEGER NOT NULL,
  UNIQUE (trace_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_checkpoints_trace ON checkpoints(trace_id, seq);

-- ------------------------------------------------------------- provenance ----
--
-- What memory this run was handed, recorded at the time. Retrieval is gated once,
-- before the loop, so this row is the audit trail for "could this run have seen
-- that note?" — a question the note files themselves can never answer after the
-- fact, because they change.
ALTER TABLE runs ADD COLUMN memory_used TEXT;

-- Which adapter actually executed, when a run was resumed into a different one, and
-- how many times it has been resumed. A run resumed three times is a fact worth
-- being able to see.
ALTER TABLE runs ADD COLUMN resumed_count INTEGER NOT NULL DEFAULT 0;
