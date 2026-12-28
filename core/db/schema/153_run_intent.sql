-- The turn intent a run was compiled to (`core/context/turnintent.py`), as JSON: `{"kind", "wants", "tool_queries"}`. What the system took the
-- turn to be, from the owner's words alone and by rules; `wants` is the memory search decision the context stage made on it.
--
-- Owner: the loop, one write just after the run's row opens (`core/loop/run.py`). Reader: `openassist run -v`.
-- NULL is "no intent stored" (a run from before this column, or a row opened by a caller that compiled none).
-- Retention: with the run row (`core/jobs/log_prune`). Footprint: under 1 KB a run (the owner's instruction, once).
ALTER TABLE runs ADD COLUMN intent TEXT;
