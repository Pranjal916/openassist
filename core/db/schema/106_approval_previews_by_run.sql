-- A shown action belongs to one run's hold on one call, not to the call id alone.
--
-- 034 keyed `approval_previews` by `span_id`, but a model's call id repeats across runs, and
-- `record_preview` writes with INSERT OR REPLACE: run B's hold on a reused call id replaced
-- run A's row, so run A's card and history lost the action it had been shown. Every read is
-- trace-scoped (`previews.preview_for`), so the loss showed as "no preview", never a wrong
-- one; this key keeps both. The JOIN sites already match on both columns.
--
-- A rebuild, since SQLite cannot change a primary key in place. Columns, order and rows are
-- kept exactly (034 + 050 + 058 + 087).
CREATE TABLE approval_previews_by_run (
  span_id         TEXT NOT NULL,
  trace_id        TEXT NOT NULL,
  kind            TEXT NOT NULL,
  ns              TEXT NOT NULL,
  path            TEXT,
  expected_sha256 TEXT,
  why             TEXT,
  diff            TEXT NOT NULL,
  created_ms      INTEGER NOT NULL,
  tool            TEXT,
  action          TEXT,
  arguments       TEXT,
  preview_mac     TEXT,
  PRIMARY KEY (span_id, trace_id)
);

INSERT INTO approval_previews_by_run
  (span_id, trace_id, kind, ns, path, expected_sha256, why, diff, created_ms,
   tool, action, arguments, preview_mac)
SELECT span_id, trace_id, kind, ns, path, expected_sha256, why, diff, created_ms,
       tool, action, arguments, preview_mac
FROM approval_previews;

DROP TABLE approval_previews;
ALTER TABLE approval_previews_by_run RENAME TO approval_previews;

CREATE INDEX IF NOT EXISTS idx_approval_previews_trace ON approval_previews(trace_id);
