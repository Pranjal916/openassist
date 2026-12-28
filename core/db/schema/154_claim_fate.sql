-- A struck claim's fate: what a question about the past ("where did we live before Marrowick") may be shown, and what it may never be.
--
-- `struck_on` is the day of the strike (`superseded <day>`), NULL on a live line. `fate` is `core.memory.domain.fate.of` of the strike's reason: `superseded` when the claim was replaced
-- (curation's `superseded by <day note>`, an owner's edit, a merge), `gone` for every other strike (forgotten by the owner, moved, unpinned, a reason not known), '' on a live line.
-- Only a `superseded` row is history (`core.memory.adapters.index.search_claims` with `history`); a forgotten claim stays out of every search, as `struck` already keeps it.
--
-- DERIVED (CLAUDE.md invariant 7), from the strike line's own text. Owner: the indexer (`core.memory.adapters.index._reindex_claims`), on every reindex and write of a note; reader:
-- `search_claims`. Retention and footprint: those of the claim row, a date and one word. The rows are emptied and `serve` refills them at start
-- (`core.memory.adapters.index.backfill_claims`), as migrations 114 and 145 did.
ALTER TABLE claims ADD COLUMN struck_on TEXT;
ALTER TABLE claims ADD COLUMN fate TEXT NOT NULL DEFAULT '';
DELETE FROM claims;
