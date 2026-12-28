-- A dump that turns out to be worth keeping becomes a note, and the row says which.
--
-- The ask has two halves and only the first was built: a user can dump a random thought,
-- and the BRAIN GETS UPDATED and remembers to bring it to their attention. Capture and classification
-- shipped first; the verdict `remember` then went nowhere. `writer.remember` and
-- the classifier both existed and had never been joined, so "the brain updates" was the one
-- gap in the daily loop that was a missing wire rather than missing work.
--
-- ONE COLUMN, and it is the audit trail rather than a convenience.
--
-- The rule that loosened writes is what makes this one legal at all: actions
-- inside this machine may flow when they are audited and tagged in the brain log. The audit
-- condition spells out what audited means -- what changed, which run, and reconstructable afterwards.
-- A note that appeared in a brain with nothing linking it back to the thought that caused it
-- would satisfy the word "audited" and not the thing. So the dump row keeps the path of the
-- note it became, and the note keeps `source = dump:<id>` pointing the other way. Either
-- direction alone is a claim; both directions are a reconstruction.
--
-- IT IS ALSO THE IDEMPOTENCY KEY, and that is not a coincidence.
--
-- `classify_pending` retries, the 06:30 sweep re-reads anything a restart interrupted, and a
-- replayed run must not deposit a second copy of the same thought. `writer.remember`'s
-- containment dedupe would usually catch it, but "usually" is the wrong strength for a write
-- into the owner's brain: dedupe is a ratio over text, so two runs of the same dump could
-- both write when the ratio landed under the threshold. A row that already names its note is
-- a row that has already been written, and that check is exact.
--
-- NULL is therefore not "failed" -- it is "not a note", which is the honest state for every
-- task, question and idea, and for a `remember` the writer declined as a duplicate. The
-- three-state discipline migration 026 was written to protect (see its comment) is why this
-- column does not overload NULL with an error meaning: a write that fails is a
-- `classify_error` on the row it belongs to, not a silent blank here.

ALTER TABLE todos ADD COLUMN note_path TEXT;

-- "What did my dumps become?" -- the briefing line and the Home panel both ask exactly this,
-- and it is the query the owner will run to check the promise was kept. Partial, because the
-- rows that matter are the ones that became something.
CREATE INDEX IF NOT EXISTS idx_todos_note
  ON todos(classified_ms) WHERE note_path IS NOT NULL;

-- The classifier's hot query gains a source, and a partial index's WHERE clause is part of
-- its definition -- so 026's index no longer covers every row `todos.unclassified` asks for.
--
-- ADDED BESIDE 026's INDEX RATHER THAN REPLACING IT, and the first draft of this migration
-- did replace it: `DROP INDEX` then `CREATE`. `test_every_migration_is_additive_only` caught
-- that, correctly and for a reason worth writing down. Rollback here is a checkout, which
-- works only while an older binary can open a newer database; a mechanical guard that
-- reasons about whether a particular drop is harmless would be a guard with an exception,
-- and this repo filed three defects in one day about guards whose exception was their own
-- subject. An index is cheap. The rule is not.
--
-- The cost of keeping both is one extra index maintained on inserts into a table that takes
-- a handful of rows a day. The cost of the exception would have been the next person
-- believing the additive rule has exceptions.
--
-- `qa-dump` is the journey harness's source, and it is INSIDE the classifier's queue on
-- purpose: the harness exists to prove capture and classification work on the real path.
-- What keeps it harmless is `dumps.keep_as_note`, which refuses to join a qa row to a note
-- or a research run -- the marker lives in the product's vocabulary, not in the harness's
-- discipline.
CREATE INDEX IF NOT EXISTS idx_todos_unclassified_v2
  ON todos(created_ms)
  WHERE classified_ms IS NULL AND source IN ('dump', 'voice', 'qa-dump');
