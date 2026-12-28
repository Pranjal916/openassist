-- 019_proposal_lifecycle.sql: the board forgives.
--
-- This migration exists because of a specific product failure. A user
-- tapped Apply on two stale onboarding proposals, read the (correct) refusal sentences,
-- and concluded their brain had never been onboarded at all. It had
-- been: an earlier proposal was applied and the notes were live. The rows that scared them
-- were RELICS — accepted before the payload column existed, or aimed at a root that was
-- never a vault — and the board offered no exit for them. Apply was the only verb, it
-- 409s for these rows by design, and so they sat as "waiting on you" forever.
--
-- Two columns give a proposal an exit that is not a decision:
--
-- `resolved_ms`  When the row left the queue for a reason other than accept/reject.
-- `resolved_by`  Why: 'human' (dismissed), 'proposal:<id>' (superseded — a sibling was
--                actually carried out), or 'migration:019 …' (this backfill). Distinct
--                from `decided_ms`/`decided_by` on purpose: rejecting judges the content
--                wrong, superseding says a successor exists, dismissing says a human is
--                done looking. Three different audit facts; collapsing them into one
--                column would make the trail say "rejected" where what happened was
--                "tidied away".
--
-- The backfill below retires the rows that were already dead when this migration ran.
-- Kinds are FROZEN as literals at 019-time ('namespace-map', 'promote' — the appliable
-- set as of this writing) rather than read from code: a migration replays on every fresh
-- database forever, and a Python constant that widens later would silently widen this
-- backfill with it.
--
-- Clause A — fulfilled elsewhere. An accepted-but-unapplied proposal whose job+kind
-- family contains a row that WAS applied. State-based, never temporal: a later proposal
-- can be created AFTER the first was applied, so "older than the applier" would miss it.
-- Deliberately NOT root-scoped, unlike the runtime supersede hook in core/proposals.py: such
-- a proposal's root can be the instance's own store (the self-ingest zombie), and at 019-time exactly one
-- vault exists. A true two-vault owner whose second mapping is retired here can re-run
-- `openassist onboard <root> --propose` — the loss is a re-scan, not data.
--
-- Clause B — unresolvable. A namespace-map with no usable payload.root predates the
-- payload column (added early in this project); its apply path can only ever 409 "does not record which vault
-- it is about". Nothing can ever carry it out, so it is not waiting on anyone.
-- `json_valid` guards the extract so one malformed payload cannot abort the transaction.
--
-- Pending rows, advisory kinds, release relics and the applied proposal itself are
-- untouched.
--
-- A before B, so a row matching both records the applier, which is the better answer.
--
-- events stays at exactly 20 columns. Nothing here touches it.

ALTER TABLE proposals ADD COLUMN resolved_ms INTEGER;

ALTER TABLE proposals ADD COLUMN resolved_by TEXT;

-- Clause A: fulfilled elsewhere.
UPDATE proposals SET
  status      = 'superseded',
  resolved_ms = CAST(strftime('%s', 'now') AS INTEGER) * 1000,
  resolved_by = 'proposal:' || (
    SELECT s.id FROM proposals s
    WHERE s.job = proposals.job AND s.kind = proposals.kind
      AND s.applied_ms IS NOT NULL
    ORDER BY s.applied_ms ASC LIMIT 1
  )
WHERE status = 'accepted'
  AND applied_ms IS NULL
  AND kind IN ('namespace-map', 'promote')
  AND EXISTS (
    SELECT 1 FROM proposals s
    WHERE s.job = proposals.job AND s.kind = proposals.kind
      AND s.applied_ms IS NOT NULL
  );

-- Clause B: unresolvable.
UPDATE proposals SET
  status      = 'superseded',
  resolved_ms = CAST(strftime('%s', 'now') AS INTEGER) * 1000,
  resolved_by = 'migration:019 unresolvable — no vault root recorded in the payload'
WHERE status = 'accepted'
  AND applied_ms IS NULL
  AND kind = 'namespace-map'
  AND (payload IS NULL
       OR NOT json_valid(payload)
       OR json_extract(payload, '$.root') IS NULL);
