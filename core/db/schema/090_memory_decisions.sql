-- One row per claim decision the curator/extractor made, under the run's own trace_id.
-- `GET /api/v1/memory/changes` (core/api/v1/notes.py) joins these back onto the run row for
-- its per-claim list — `extracted / promoted / struck / dropped-ungrounded / echo /
-- dropped-sensitive`.
--
-- A TABLE OF ITS OWN, not a list packed into `runs.output`: that column, and
-- `job_runs.reason`, are read as plain prose everywhere else in the product —
-- `core/reads/runs.py`, `core/reads/trace.py`'s answer step, `core/reads/schedule.py`'s
-- `last_reason` (the Tasks tooltip), `core/cli/memory.py`, and rendered unconditionally by
-- `RunOpened.tsx` and `Tasks.tsx` — so a delimiter and a structured blob behind it would
-- reach every one of those surfaces. They carry only the human summary line, same as any
-- other job; this table is the one place the structured list lives.
--
-- `claim` never holds text the sensitive guard dropped: a `dropped-sensitive` row carries a
-- fixed placeholder (`core/memory/curate.py` `SENSITIVE_PLACEHOLDER`).
--
-- `INSERT OR REPLACE` on `(trace_id, seq)`: one run's decisions in the order made; writing
-- the same run's list again replaces it rather than doubling it.
CREATE TABLE IF NOT EXISTS memory_decisions (
  trace_id TEXT NOT NULL,
  seq      INTEGER NOT NULL,
  claim    TEXT NOT NULL,
  decision TEXT NOT NULL,
  audit_id TEXT,
  PRIMARY KEY (trace_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_memory_decisions_trace ON memory_decisions(trace_id);
