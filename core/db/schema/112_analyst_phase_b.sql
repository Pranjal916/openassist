-- WHAT THE ANALYST'S MODEL DID ON A RUN (docs/specs/analyst.md, core/jobs/analyst_b.py).
--
-- Phase B asks a local model once per run, in a reader box, over fenced digests of the day's rows.
-- `model` is the model it asked and `box_kind` the box it asked from (both NULL when no model was
-- there to ask). `phase_b` is `ok` or `unavailable: <why>` (no local model, no box, the pinned skill
-- refused, an unusable answer): an unavailable run still stored and paged Phase A's findings.
-- `b_kept` counts the model's findings kept because they raised a Phase-A tier (stored with
-- `analyst_findings.source = 'B'`); `b_lowered` counts those dropped because they lowered one.
--
-- 110's `model-only` tier value stays and nothing writes it: `source = 'B'` is the model's mark, and
-- a kept model finding keeps the tier the model gave it.
-- ADDITIVE: a previous release opened against this database never reads these columns.
ALTER TABLE analyst_runs ADD COLUMN model TEXT;
ALTER TABLE analyst_runs ADD COLUMN box_kind TEXT;
ALTER TABLE analyst_runs ADD COLUMN phase_b TEXT;
ALTER TABLE analyst_runs ADD COLUMN b_kept INTEGER NOT NULL DEFAULT 0;
ALTER TABLE analyst_runs ADD COLUMN b_lowered INTEGER NOT NULL DEFAULT 0;
