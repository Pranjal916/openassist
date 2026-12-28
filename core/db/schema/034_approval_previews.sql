-- What the owner is actually being asked to allow.
--
-- "An approval must SHOW the action it is asking about" (CLAUDE.md). A bad proposal can
-- read plausibly, so the human is not the safety margin -- the shown action is. For a note edit the
-- shown action is the DIFF. `edit_note(path="Life/note.md")` is a label; it tells a reader which
-- note and nothing whatever about what happens to it.
--
-- WHY THIS IS NOT ON THE APPROVALS ROW. Approval rows are written by `core.audit.ingest` from
-- the gateway's JSONL, and that log carries `input_digest` -- one collapsed, truncated line --
-- and nothing else, on purpose: the gateway never writes raw tool input, because tool input is
-- the owner's private content. Widening the audit record to carry a full diff would push note
-- text through the one component that has been deliberately kept from seeing it. So the preview
-- is computed in core, where the arguments already are, and joined to the approval on `span_id`
-- -- the same tool_use_id the gateway and the event log already share, which is why no
-- correlation table is needed here either.
--
-- `expected_sha256` IS PART OF THE SHOWING. It records which version of the note the diff was
-- computed against, and `safe_write` compares against it when the tap finally comes. An
-- approval can sit for hours; the owner may edit that very note in a notes app while it waits. If
-- they do, the resumed write REFUSES rather than applying a diff to text nobody looked at. That
-- is what keeps a diff shown at 10:02 and approved at 18:40 honest, and it is why this column
-- lives beside the diff rather than being recomputed later.
--
-- One row per held call, not per approval: the approval row may not exist yet when this is
-- written (the gateway's audit is folded in asynchronously), and `span_id` is the identifier
-- both sides already agree on.
CREATE TABLE IF NOT EXISTS approval_previews (
  span_id         TEXT PRIMARY KEY,
  trace_id        TEXT NOT NULL,
  kind            TEXT NOT NULL,   -- 'note_edit' today; the column is here so the next kind
                                   -- of shown action does not need a migration to be told apart
  ns              TEXT NOT NULL,
  path            TEXT,
  expected_sha256 TEXT,
  why             TEXT,            -- the model's one line, shown beside the diff, never instead of it
  diff            TEXT NOT NULL,
  created_ms      INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_approval_previews_trace ON approval_previews(trace_id);
