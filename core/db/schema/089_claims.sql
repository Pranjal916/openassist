-- The claim line becomes the unit of memory, not the file.
--
-- A search hit is one claim line, never a note's opening bytes: a hit cut from the top of a
-- file loses the claim a query wanted from any daily note past its first few claims, and
-- cross-day recall fails silently. `core/memory/folder.claims()` parses the unit, a claim
-- line (`- <text> — <source>`, `folder.Claim`); this table is that parse, materialised and
-- searchable.
--
-- AN INSTALL INDEXED BEFORE THIS TABLE meets it empty while its `notes` rows are current;
-- `serve` fills it at start (`core.memory.index.backfill_claims`, from
-- `core.cli.runs._sweep_on_start`).
--
-- DERIVED AND REBUILDABLE (CLAUDE.md invariant 7), like `notes`/`notes_fts2`: `claims` holds
-- nothing a file does not also hold, `core.memory.index.reindex()` rebuilds it from
-- `folder.claims()` on every file `store.walk()` returns, and a row that disagrees with its
-- file is a bug in the index, never a second truth to reconcile.
--
-- `UNIQUE(path, line_no)` is what makes an upsert well-defined: a file rewritten keeps its old
-- line numbers only where nothing above them changed, so `core.memory.index.upsert()` deletes
-- a path's rows outright and re-inserts from a fresh parse rather than trying to diff old
-- lines against new ones.
--
-- `struck` is denormalised off `folder.is_struck()` rather than left to a reader to
-- recompute from `text`, because "never hand a superseded claim to a turn" is the one
-- invariant every caller of this table must get right, and a column a query can `WHERE` on
-- is harder to get wrong than a regex a caller might forget to run.
--
-- A SEPARATE FTS TABLE, like `notes_fts2` (`023_tags_fts.sql`) and for the same reason: FTS5
-- has no `ALTER TABLE ADD COLUMN`, so a future indexed column means a new virtual table, not a
-- rebuild of this one. `claims_fts` is `content='claims'` (external content — no text
-- duplicated) with the same `porter unicode61` tokenizer `notes_fts2` uses, so a query built
-- by `core.memory.fts.escape_fts` behaves identically against either.

CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    day TEXT,
    text TEXT NOT NULL,
    source TEXT,
    struck INTEGER NOT NULL DEFAULT 0,
    UNIQUE(path, line_no)
);

CREATE VIRTUAL TABLE IF NOT EXISTS claims_fts USING fts5(
    text,
    content='claims', content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS claims_ai AFTER INSERT ON claims BEGIN
  INSERT INTO claims_fts (rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS claims_ad AFTER DELETE ON claims BEGIN
  INSERT INTO claims_fts (claims_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS claims_au AFTER UPDATE ON claims BEGIN
  INSERT INTO claims_fts (claims_fts, rowid, text) VALUES ('delete', old.id, old.text);
  INSERT INTO claims_fts (rowid, text) VALUES (new.id, new.text);
END;
