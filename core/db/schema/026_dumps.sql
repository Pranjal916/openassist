-- Thought dumps land on the todos substrate, not in a table of their own.
--
-- The ask: a user can dump a random thought, and the brain gets updated and remembers to
-- bring it to their attention, or does some research and keeps it ready for review. The
-- design decision that shapes this migration is the constraint on it:
-- a dump lands as a row IMMEDIATELY, offline, before anything classifies it, or the box
-- lies about having saved the thought.
--
-- WHY NO NEW TABLE. `todos` already carries free text the owner typed, with a `source`
-- column whose comment says out loud that it "takes any string so a future source is not a
-- migration" — so 'dump' and 'voice' need no schema change to be sources. It already has
-- reversible ticking, containment dedupe, ns, session_id and trace_id. the backlog:264-265
-- states the rule this follows: "building a third store for it would be the mistake." What
-- a dump needs that a todo lacks is not a place to live, it is three facts about a
-- classification that happens later. So: three columns, not a table.
--
-- THE THREE COLUMNS EXIST TO KEEP THREE STATES APART, which is the whole point.
-- `surface-lies` is this project's largest defect class (23 of 87) and its signature is
-- exactly this: not-yet-done, done-and-empty, and broken rendering as the same thing. So
--
--   classified_ms IS NULL and classify_error IS NULL  -> NOT YET CLASSIFIED. Normal, and
--        the only state a dump has between the 201 and the next scheduler tick.
--   classified_ms IS NOT NULL and kind IS NOT NULL    -> CLASSIFIED. `kind` is the verdict.
--   classify_error IS NOT NULL                        -> THE CLASSIFIER FAILED on this row.
--        Kept ON THE ROW rather than only in a log, because a dump the owner can see and
--        cannot explain is worse than one that says why.
--
-- A fourth state that reads as success must never be possible: `kind` is only ever written
-- in the same statement as `classified_ms`.
--
-- `kind` is TEXT and not a CHECK constraint on purpose. The four verdicts today are
-- remember / task / question / idea, and the vocabulary is younger than the table. A CHECK
-- would make the fifth verdict a migration, which is the mistake `source` already avoided.

ALTER TABLE todos ADD COLUMN kind           TEXT;
ALTER TABLE todos ADD COLUMN classified_ms  INTEGER;
ALTER TABLE todos ADD COLUMN classify_error TEXT;

-- The classifier's only hot query: "what has not been looked at yet?" Partial for the same
-- reason as idx_todos_open — bounded by the backlog of unclassified rows, which should be
-- near-empty in steady state, rather than by every dump ever captured. If this index is
-- large, the classifier is not running, and that is worth being able to notice.
CREATE INDEX IF NOT EXISTS idx_todos_unclassified
  ON todos(created_ms) WHERE classified_ms IS NULL AND source IN ('dump', 'voice');
