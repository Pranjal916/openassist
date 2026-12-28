-- The audit trail learns there is more than one kind of act.
--
-- `memory_writes` (033) was built when the primitive had exactly two verbs — create a note,
-- overwrite a note — and `created_note` was enough to tell them apart. THE BRAIN IS
-- FULLY MACHINE-MANAGED, which adds the verbs this table cannot
-- currently express: a note leaving the brain (a quarantine move, never an unlink), a note
-- coming back, and a note changing its name or its namespace. An audit row that cannot say
-- WHICH act happened is a trail a reader has to reconstruct from byte counts, which is the
-- state this table exists to prevent.
--
-- `op` is a closed vocabulary owned by `core/memory/writes.py::OPS` — write | create |
-- delete | move | restore — asserted in Python rather than a CHECK constraint here, the same
-- decision migration 067 records for `nudge_attempt.reason` and for the same reason: the set
-- is a product decision this table should not have to be migrated to change.
--
-- THE BACKFILL IS A RESTATEMENT, NOT A GUESS: every existing row already declares
-- `created_note`, so `op` is derived from a flag the write itself asserted at the time.
--
-- `reverts_audit_id` is the chain link the revert road never had. Until now the only linkage
-- between a write and its undo was the free-text `actor` column, so "was this ever reverted"
-- was a prose question. It is a self-reference by VALUE, deliberately not a FOREIGN KEY:
-- rows are folded from JSONL in file order and an undo can be folded before the write it
-- undoes (a restored backup, a hand-reset cursor - the exact cases writes.py already
-- tolerates as orphan commits), so a constraint would refuse the fold that most needs to land.
--
-- `quarantine_path` is where a withdrawn note actually went - absolute, recorded so the
-- restore is a lookup rather than a search, same as `librarian_item.original_path` one
-- migration family over (065). `path_before`/`path_after` carry a move's two names; for
-- every other op they are NULL and `path` remains the note's one name.

ALTER TABLE memory_writes ADD COLUMN op TEXT NOT NULL DEFAULT 'write';
ALTER TABLE memory_writes ADD COLUMN path_before TEXT;
ALTER TABLE memory_writes ADD COLUMN path_after TEXT;
ALTER TABLE memory_writes ADD COLUMN reverts_audit_id TEXT;
ALTER TABLE memory_writes ADD COLUMN quarantine_path TEXT;

UPDATE memory_writes SET op = 'create' WHERE created_note = 1;

-- "Was this write ever undone" becomes one indexed lookup instead of a scan.
CREATE INDEX IF NOT EXISTS idx_memory_writes_reverts ON memory_writes(reverts_audit_id)
  WHERE reverts_audit_id IS NOT NULL;
