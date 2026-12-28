-- The owner's own filing system becomes searchable.
--
-- Migration 011 added `notes.tags` and wrote down why: a notes folder is usually tagged;
-- retrieval that ignores tags is ignoring the owner's own filing system. It then stored the
-- column and never indexed it. Since then `tags` has fed the graph view and the API's note
-- payloads and contributed nothing to finding a note. In a typical vault the notes that carry
-- tags are the ones the owner wrote by hand and chose to file (imported conversation
-- transcripts carry none), so this lands almost entirely on them.
--
-- WHY A SECOND TABLE INSTEAD OF ALTERING THE FIRST.
--
-- FTS5 has no `ALTER TABLE … ADD COLUMN` at all, so a column can only be added by dropping and
-- recreating the table. `tests/test_release.py::test_every_migration_is_additive_only` forbids
-- exactly that, and it is right to: "roll the code back" is a checkout, and a checkout is only
-- safe while an older binary can still open a newer database. A dropped table turns revert
-- into restore-a-snapshot.
--
-- The first draft of this migration dropped `notes_fts` and the guard caught it. Weakening the
-- guard was the available shortcut and would have been the wrong move twice over — the same
-- period had filed two defects about guards too narrow to see the thing they existed to check, so
-- widening a hole to fit today's migration is not a trade a migration gets to make.
--
-- So: `notes_fts2` carries the new column list and becomes what `search()` queries.
-- `notes_fts` STAYS, with its original triggers, still maintained, still correct — a
-- rollback-only artifact. That costs a second FTS index over the same content: roughly double
-- the index bytes and two trigger writes per note instead of one. At a few hundred notes
-- that is nothing measurable, and it buys a rollback that is still a checkout.
--
-- REMOVING `notes_fts` LATER IS A DELIBERATE DECISION, NOT A CLEANUP. It needs the same
-- additive-migration conversation this comment is having, once the rollback window for every
-- release that reads it has genuinely passed. Do not let a future tidying pass delete it
-- casually; if it goes, the reason goes in the migration that removes it.
--
-- WHY THE REBUILD IS IN HERE AND NOT LEFT TO `reindex()`.
--
-- Because `reindex()` cannot do it, and its own docstring says why (`core/memory/index.py`):
-- it skips any file whose sha256 is unchanged, so no trigger fires and a new column stays
-- empty. That is precisely what happened to `tags` itself in migration 011 — every existing row kept
-- `tags = NULL` and every reindex since looked at an unchanged hash and moved on. Repeating it
-- would be the same defect twice in the same column. `'rebuild'` reads straight from the
-- content table, so it needs no file on disk and no hash comparison.
--
-- WHAT THIS STILL CANNOT FIX, stated so nobody reads more into it: a note whose `notes.tags`
-- is NULL because it was indexed before migration 011 has nothing to index, and `'rebuild'`
-- will faithfully index nothing. Those rows need `openassist memory reindex --force` to re-read the
-- file. This makes the INDEX correct with respect to the TABLE; only a forced reindex makes the
-- table correct with respect to the vault.

-- Column ORDER is load-bearing: `bm25()` takes weights positionally, so `tags` going third is
-- what `core.memory.index.BM25_WEIGHTS` describes. A future column appends; it never inserts.
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts2 USING fts5(
  title, body, tags, ns UNINDEXED,
  content='notes', content_rowid='id',
  tokenize='porter unicode61'
);

-- Parallel triggers, distinct names. The 004 triggers keep feeding `notes_fts`; these feed
-- `notes_fts2`. Both fire on the same write, which is what keeps the rollback index true.
CREATE TRIGGER IF NOT EXISTS notes_ai2 AFTER INSERT ON notes BEGIN
  INSERT INTO notes_fts2 (rowid, title, body, tags, ns)
  VALUES (new.id, new.title, new.body, new.tags, new.ns);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad2 AFTER DELETE ON notes BEGIN
  INSERT INTO notes_fts2 (notes_fts2, rowid, title, body, tags, ns)
  VALUES ('delete', old.id, old.title, old.body, old.tags, old.ns);
END;
CREATE TRIGGER IF NOT EXISTS notes_au2 AFTER UPDATE ON notes BEGIN
  INSERT INTO notes_fts2 (notes_fts2, rowid, title, body, tags, ns)
  VALUES ('delete', old.id, old.title, old.body, old.tags, old.ns);
  INSERT INTO notes_fts2 (rowid, title, body, tags, ns)
  VALUES (new.id, new.title, new.body, new.tags, new.ns);
END;

INSERT INTO notes_fts2 (notes_fts2) VALUES ('rebuild');
