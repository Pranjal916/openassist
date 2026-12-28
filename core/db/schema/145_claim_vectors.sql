-- The meaning arm of memory: one vector per claim text, in an ordinary table beside `claims`, and the space lens's `sealed` flag in place of Own / Shared.
--
-- `claim_vectors` is DERIVED (CLAUDE.md invariant 7): `memory reindex` and the embed job (`core.jobs.embed`) rebuild it from the claim lines through the
-- owner's on-machine embedder, and nothing here is a second truth. It is a PLAIN TABLE and not a `vec0` virtual table on purpose: a virtual table errors in any process that has not
-- loaded the extension (`core/db/migrate.py` skips one for that reason), where a BLOB column is read by migrations, backups and the schema check as any other. Ranking is
-- sqlite-vec's scalar `vec_distance_cosine` over the BLOBs (`core.memory.adapters.vectors`), a brute-force scan that is milliseconds at the sizes one owner reaches.
--
-- A row is keyed by the text it holds (`text_key`, a hash of the claim's text) and the model and width that made it, never by a claim row: `reindex` deletes and re-inserts a note's claims, and a vector
-- must outlive that, as it does a move that gives a claim a new id. `model` and `dim` are in the key so that a model or width change adds a second set beside the first until the job has
-- re-embedded, and the arm reads only the set the owner's settings name. `vec` is `dim` little-endian float32, unit length.
ALTER TABLE claims ADD COLUMN text_key TEXT NOT NULL DEFAULT '';
-- Rows are re-derived with their key at the next start (`core.memory.adapters.index.backfill_claims`), as migration 114 did for the identity columns.
DELETE FROM claims;
CREATE INDEX IF NOT EXISTS idx_claims_text_key ON claims(text_key);

-- A ROWID TABLE WITH A UNIQUE KEY, NOT `WITHOUT ROWID`: a WITHOUT ROWID table keeps a row in an index b-tree, which spills anything over about 1 KB to overflow pages, and a 768-wide vector is 3 KB.
-- The scan was nine times slower; a rowid table keeps the vector in its row.
CREATE TABLE IF NOT EXISTS claim_vectors (
  id          INTEGER PRIMARY KEY,
  text_key    TEXT    NOT NULL,
  model       TEXT    NOT NULL,
  dim         INTEGER NOT NULL,
  vec         BLOB    NOT NULL,
  embedded_ms INTEGER NOT NULL,
  UNIQUE (text_key, model, dim)
);
-- The widths kept for a model, found without reading the vectors themselves (`vectors.stored_dim`, once a turn).
CREATE INDEX IF NOT EXISTS idx_claim_vectors_model ON claim_vectors(model, dim);

-- A space's area is open to every chat by default: the space is a lens that boosts, not a wall. `memory_sealed` is the owner's per-area opt-in to the wall, for an area that should be read
-- only by chats started in its own space (health, money). It replaces `memory_shared`, whose default was the wall.
--
-- EVERY WALL THAT STOOD STAYS. Own area (`memory_shared` 0) was the default, so a space with no layout row was walled as much as one whose row says so, and a row can exist only because a block was
-- hidden: nothing says which of them the owner chose, so each is sealed, and the owner opens what they want open on the Memory tab. Only an area that was shared comes out open. An area added after this
-- (a space installed later) has no row and is open. This file was corrected after a first version; a database that ran the first version lost its walls with the column, and
-- 150 seals every area on it again (an area the owner had shared comes out sealed too).
ALTER TABLE space_layouts ADD COLUMN memory_sealed INTEGER NOT NULL DEFAULT 0 CHECK (memory_sealed IN (0, 1));
UPDATE space_layouts SET memory_sealed = 1 - memory_shared;
INSERT INTO space_layouts (space, hide, title, memory_sealed, updated_ms)
  SELECT name, '[]', NULL, 1, CAST(strftime('%s', 'now') AS INTEGER) * 1000 FROM spaces WHERE name NOT IN (SELECT space FROM space_layouts);
ALTER TABLE space_layouts DROP COLUMN memory_shared;
