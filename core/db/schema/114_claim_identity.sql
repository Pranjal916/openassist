-- A claim gets an identity, a kind and a state the owner's page can list by.
--
-- `claim_id` is `sha256(path NUL normalised text NUL nth)[:16]` (`core.memory.domain.claimid`).
-- A move changes the path and an edit changes the text, so either gives the claim a NEW id; an id
-- that survived one would need a registry the files do not carry. `nth` counts the earlier copies
-- of the same text in the note, struck ones included, so a repeated line has its own id and
-- striking an earlier copy renumbers nothing.
--
-- `kind`: head, day, person, area, persona, or note for any other folder note. `area`: the slug of
-- an area note, else ''. `pinned`: a line under the head's `## Pinned` heading. `state`: live, or
-- superseded for a struck line; a held line is never a row, since `PENDING-HEAD.md` is never indexed.
--
-- DERIVED (CLAUDE.md invariant 7): the rows are emptied and `serve` refills them at start
-- (`core.memory.adapters.index.backfill_claims`) with the new columns, from the files.

ALTER TABLE claims ADD COLUMN claim_id TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN kind TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN area TEXT NOT NULL DEFAULT '';
ALTER TABLE claims ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0;
ALTER TABLE claims ADD COLUMN state TEXT NOT NULL DEFAULT 'live';
DELETE FROM claims;
CREATE INDEX IF NOT EXISTS idx_claims_claim_id ON claims(claim_id);
