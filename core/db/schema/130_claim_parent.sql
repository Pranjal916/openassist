-- A claim may say which claim it was built from.
--
-- `parent` is the `claim_id` of the claim a promotion was made from, carried in the claim's own source tag
-- (`built on <id>, `, `core.memory.domain.claimedit.derived_source`) because the files are the memory
-- and this column is only their index. It is "" for a claim that stands on its own. An edit or a move gives
-- a claim a new id, so a parent that was edited or moved stops naming a live claim and its children stand on
-- their own again: an id that outlived either would need a registry the files do not carry.
--
-- DERIVED (CLAUDE.md invariant 7): the rows are emptied and `serve` refills them at start
-- (`core.memory.adapters.index.backfill_claims`) with the new column, from the files.

ALTER TABLE claims ADD COLUMN parent TEXT NOT NULL DEFAULT '';
DELETE FROM claims;
CREATE INDEX IF NOT EXISTS idx_claims_parent ON claims(parent) WHERE parent != '';
