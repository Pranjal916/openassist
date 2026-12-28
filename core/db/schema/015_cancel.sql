-- A run can be stopped from the surface that is showing it.
--
-- The Stop button in chat aborted the browser's fetch and nothing else. The page stopped
-- receiving frames, the composer came back, and the run carried on — still spending, still
-- calling tools, still writing ledger rows, invisibly. That is the control-surface rule
-- ("any in-flight run is cancellable from the surface showing it") being false, and it is
-- also the worse half of the project's own worst-failure-mode: the indicator said stopped
-- and the mechanism kept going.
--
-- A column rather than an in-process set, because the thing to be stopped is often in
-- another process — a scheduled job runs in the daemon, not in the server answering the
-- click. A row both can read is the only signal that crosses that gap.
--
-- Additive only. `events` is untouched and still has exactly 20 columns.

ALTER TABLE runs ADD COLUMN cancel_requested_ms INTEGER;
ALTER TABLE runs ADD COLUMN cancel_requested_by TEXT;

-- Every reader asks the same question — "has this specific run been asked to stop" — on a
-- primary key, so no index is needed. Recorded here so the absence is a decision.
