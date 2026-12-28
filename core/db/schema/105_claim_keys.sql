-- A claim is findable by its note's question, title and aliases, and ages by its note's date.
--
-- `keys` is the owning note's `question:` line, its title and its `aliases:`, indexed beside the
-- claim text in `claims_fts` (weighted by `memory.caps.keys_weight`), so a paraphrase of the
-- note's question reaches every claim under it. `as_of` and `volatility` are the note's own
-- frontmatter: retrieval tie-breaks equal scores by `as_of` and sinks a `fast` note's claims
-- past `memory.caps.fast_days`, never hiding one.
--
-- FTS5 cannot add a column, so `claims_fts` is rebuilt with `keys` (as 089 foresaw). `claims`
-- is derived (CLAUDE.md invariant 7): it is emptied and `serve` refills it at start
-- (`core.memory.index.backfill_claims`), with the new columns, from the files.

DROP TRIGGER IF EXISTS claims_ai;
DROP TRIGGER IF EXISTS claims_ad;
DROP TRIGGER IF EXISTS claims_au;
DROP TABLE IF EXISTS claims_fts;
DELETE FROM claims;
ALTER TABLE claims ADD COLUMN keys TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN as_of TEXT;
ALTER TABLE claims ADD COLUMN volatility TEXT NOT NULL DEFAULT '';

CREATE VIRTUAL TABLE claims_fts USING fts5(
    text, keys,
    content='claims', content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER claims_ai AFTER INSERT ON claims BEGIN
  INSERT INTO claims_fts (rowid, text, keys) VALUES (new.id, new.text, new.keys);
END;
CREATE TRIGGER claims_ad AFTER DELETE ON claims BEGIN
  INSERT INTO claims_fts (claims_fts, rowid, text, keys) VALUES ('delete', old.id, old.text, old.keys);
END;
CREATE TRIGGER claims_au AFTER UPDATE ON claims BEGIN
  INSERT INTO claims_fts (claims_fts, rowid, text, keys) VALUES ('delete', old.id, old.text, old.keys);
  INSERT INTO claims_fts (rowid, text, keys) VALUES (new.id, new.text, new.keys);
END;
