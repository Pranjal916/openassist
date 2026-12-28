-- 013_failure_is_never_silent.sql — Failure can never again be silent.
--
-- This migration exists because of a specific product failure. A user
-- clicked Promote three times. Each click failed in ~1ms (a dispatch bug routed a release
-- proposal to the prompt-promotion applier), and each failure vanished from the UI the
-- instant it happened, because the activity panel lists operations WHERE ended_ms IS NULL
-- — a failed operation has an ended_ms by definition. The error sat in `operations.detail`
-- where only a sqlite3 shell could read it. The user clicked blind, three times.
--
-- `operations.acked_ms`   A failed operation now stays on the activity panel — first,
--                         above even `waiting` — until a human dismisses it. This column
--                         is the dismissal. NULL on a failed row means "the owner has not
--                         seen this yet"; the row leaves the panel only by being seen.
--                         Success needs no ack: an operation that ends `ok` said what it
--                         did and asks nothing further of anyone.
--
-- `bench_runs.naive_local` / `naive_cache`
--                         The bench table's honesty gap. The A/B view renders "never left
--                         the box" and "cache read" per arm, but only the openassist arm's
--                         aggregates were ever computed, so arm A rendered a hardcoded
--                         "—" forever. A comparison table where one column cannot be
--                         filled is not a comparison; these columns make the naive arm
--                         state its numbers (usually 0 and 0 — which is the point).
--
-- events stays at exactly 20 columns. Nothing here touches it.

ALTER TABLE operations ADD COLUMN acked_ms INTEGER;

-- The activity panel's new hot query: "which failures has nobody acknowledged?" Partial,
-- for the same reason as idx_operations_open — bounded by open grievances, not history.
CREATE INDEX IF NOT EXISTS idx_operations_failed_unacked ON operations(ended_ms DESC)
  WHERE status = 'failed' AND acked_ms IS NULL;

ALTER TABLE bench_runs ADD COLUMN naive_local INTEGER;

ALTER TABLE bench_runs ADD COLUMN naive_cache REAL;
