-- The chunker's own version, so a change in how a chunk is CUT invalidates old rows.
--
-- `note_chunks.sha256` records the parent note's hash and answers "has the note changed".
-- It cannot answer "has the chunker changed", and that is a real question: `start_byte` and
-- `end_byte` were written as CHARACTER offsets while `retrieval._window` slices the UTF-8
-- ENCODED note with them, so every chunk cut before this migration has offsets that are
-- wrong for any note containing a non-ASCII character before the passage. The note is
-- unchanged, so the sha matches, so nothing would ever re-cut them — the same trap
-- `index.reindex`'s docstring describes for a newly added column, arriving instead as a
-- changed MEANING for a column that was already there.
--
-- Default 0 means "cut before anyone was counting", which is exactly what every existing
-- row is. `core.memory.chunk.CUT_VERSION` is the number this is compared against.
ALTER TABLE note_chunks ADD COLUMN cut_version INTEGER NOT NULL DEFAULT 0;

-- The selection predicate reads this beside note_id, so it rides the existing index only
-- if it is covered. Cheap, and this table is re-cut in full passes.
CREATE INDEX IF NOT EXISTS idx_note_chunks_cut ON note_chunks(note_id, cut_version);
