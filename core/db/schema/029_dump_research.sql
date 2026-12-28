-- A question you dump gets researched before you next open the portal.
--
-- The dump surface has two halves. Migration 027 built the first: a thought lands, the
-- brain updates, and it comes back to your attention. This is the second, and like that
-- one it is a join between two finished parts rather than new machinery — `classify_one`
-- has produced the verdict `question`, and nothing has ever read it.
--
-- THREE COLUMNS, DELIBERATELY THE SAME SHAPE AS 026's THREE.
--
-- `classified_ms` / `kind` / `classify_error` keep three states apart that a single nullable
-- column would collapse: not yet looked at, looked at and settled, looked at and broken. A
-- research attempt has exactly the same three states and exactly the same reason to keep
-- them apart, so it gets the same vocabulary rather than a cleverer one:
--
--   researched_ms NULL                     -> not attempted; the sweep will pick it up
--   researched_ms set, report_slug set     -> answered, and the row names the document
--   researched_ms set, research_error set  -> attempted and failed, visibly, with the reason
--
-- `researched_ms` IS STAMPED WHEN THE ATTEMPT STARTS, not when it finishes, and that is the
-- load-bearing detail. A research run takes minutes and spends the plan window. If
-- the stamp landed on completion, a crash or a kill mid-run would leave the row looking
-- untouched, and the next sweep would spend the window again on the same question -- every
-- sweep, forever, on the one row that cannot finish. Stamping first turns "we crashed" into
-- one recorded attempt rather than an unbounded loop, which is the same argument the
-- catch-up-or-skip rule makes about a laptop that was asleep.
--
-- WHY NOT REUSE 027's `note_path`. A thought can be both kept and answered later, the two
-- verdicts have different failure modes, and one column holding either a note path or a
-- report slug would need a discriminator column to be readable -- which is two columns
-- again, minus the ability to have both.
--
-- The audit trail runs BOTH WAYS, as CLAUDE.md's condition (4) requires: the row names the
-- report, and the report's front matter carries `source: "dump:<id>"` pointing back. Either
-- direction alone is a claim; both directions are a reconstruction.

ALTER TABLE todos ADD COLUMN researched_ms INTEGER;
ALTER TABLE todos ADD COLUMN report_slug TEXT;
ALTER TABLE todos ADD COLUMN research_error TEXT;

-- The sweep's query: classified questions nobody has answered yet, oldest first. Partial,
-- because the rows that matter are a handful a day and the table holds every todo ever
-- ticked. The `kind` predicate is inside the index rather than beside it for the same reason
-- 027's is: a partial index's WHERE clause is part of its definition, and an index that has
-- to be filtered afterwards is a scan wearing an index's name.
CREATE INDEX IF NOT EXISTS idx_todos_unresearched
  ON todos(created_ms)
  WHERE kind = 'question' AND researched_ms IS NULL;

-- "What did my questions become?" — the briefing line and the Reports screen both ask this.
CREATE INDEX IF NOT EXISTS idx_todos_report
  ON todos(researched_ms) WHERE report_slug IS NOT NULL;
