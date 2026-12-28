-- A claim's own search keys get their own index, apart from its text.
--
-- `own_keys` is the claim's sidecar keys (`.keys/<note>.json`, `core.memory.app.keys`): other phrasings a model wrote
-- for one live `[own]` claim. They are indexed in `claim_keys_fts`, a table of their own, NOT as a third column of
-- `claims_fts`: FTS5's bm25 normalises by the whole row's length, so a column of paraphrases would move every claim's
-- text score even where its keys are never asked. `core.memory.adapters.index.search_claims` reads them only after the
-- owner's words (`retrieval.keys_wanted`). A struck claim carries none.
--
-- `claims` is derived (CLAUDE.md invariant 7): it is emptied (through the old triggers, so `claims_fts` empties with it)
-- and `serve` refills it at start (`core.memory.adapters.index.backfill_claims`), from the files.
--
-- It runs twice cleanly (a lost `schema_version` row re-applies it): the triggers are dropped before they are made,
-- the column add is tolerated by `migrate`, the index is `IF NOT EXISTS`, and the derived rows are refilled anyway.

DELETE FROM claims;
DROP TRIGGER IF EXISTS claims_ai;
DROP TRIGGER IF EXISTS claims_ad;
DROP TRIGGER IF EXISTS claims_au;
ALTER TABLE claims ADD COLUMN own_keys TEXT NOT NULL DEFAULT '';

CREATE VIRTUAL TABLE IF NOT EXISTS claim_keys_fts USING fts5(
    own_keys,
    content='claims', content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER claims_ai AFTER INSERT ON claims BEGIN
  INSERT INTO claims_fts (rowid, text, keys) VALUES (new.id, new.text, new.keys);
  INSERT INTO claim_keys_fts (rowid, own_keys) VALUES (new.id, new.own_keys);
END;
CREATE TRIGGER claims_ad AFTER DELETE ON claims BEGIN
  INSERT INTO claims_fts (claims_fts, rowid, text, keys) VALUES ('delete', old.id, old.text, old.keys);
  INSERT INTO claim_keys_fts (claim_keys_fts, rowid, own_keys) VALUES ('delete', old.id, old.own_keys);
END;
CREATE TRIGGER claims_au AFTER UPDATE ON claims BEGIN
  INSERT INTO claims_fts (claims_fts, rowid, text, keys) VALUES ('delete', old.id, old.text, old.keys);
  INSERT INTO claims_fts (rowid, text, keys) VALUES (new.id, new.text, new.keys);
  INSERT INTO claim_keys_fts (claim_keys_fts, rowid, own_keys) VALUES ('delete', old.id, old.own_keys);
  INSERT INTO claim_keys_fts (rowid, own_keys) VALUES (new.id, new.own_keys);
END;
