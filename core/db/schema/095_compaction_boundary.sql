-- Where a manual compaction's summary stops covering.
--
-- `messages.kind = 'compaction'` (092's free-text column, spent a second time) marks the
-- row `POST /sessions/{id}/compact` writes on a real shrink; this column says, on that row
-- alone, the id of the LAST message its summary covers. `core/shell/sessions.history` walks
-- forward from it to replay the opening, the summary, then the head-path rows after the
-- boundary — never the ones in between, which is the whole point of having asked for it.
--
-- NULLABLE, and NULL on every row this migration did not touch: the column names a fact only
-- one kind of row has, the same reasoning `048_branches.sql` gives for `parent_id` and
-- `replaces_id`. `ON DELETE SET NULL`, not CASCADE, for their reason too — deleting the last
-- covered message must not cascade into deleting the summary that says it once existed.

ALTER TABLE messages ADD COLUMN compaction_boundary_id INTEGER
    REFERENCES messages(id) ON DELETE SET NULL;
