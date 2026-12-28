-- A run that was denied a tool stops reporting a bare `ok`.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).
--
-- Found by clicking approve on a queued item and getting
-- "cannot resume …: run already completed successfully".
--
-- What had happened: the gateway blocked a *builtin* tool, the `claude` agent routed
-- around the block, answered without it, and the run finished. `runs.status` recorded
-- `ok`. Nothing anywhere recorded that the answer had been produced under a constraint
-- the human never agreed to — so the run claimed a clean bill of health while the
-- approval it was waiting on sat in the queue forever, unresolvable.
--
-- The irreversible-action check already drew this distinction once, for the case where a guardrail STOPS a run:
-- `ArmResult.INCOMPLETE` exists so an approval pause could not be scored as a wrong
-- answer, because if that stood the next round of tuning would be aimed at removing the
-- guardrails. This is the same argument for the case where a guardrail does not stop the
-- run but silently changes its answer — which is the more dangerous of the two, since it
-- leaves no gap where a human would notice something was missing.
--
-- Deliberately a column on `runs` rather than a derived query. It is a property of the
-- run, the bench needs to record it per row, and re-deriving it from the event log every
-- time it is displayed would mean the ledger and the bench could disagree about the same
-- run depending on when each one asked.

ALTER TABLE runs ADD COLUMN constrained INTEGER NOT NULL DEFAULT 0;

-- Backfill from the event log, which has had the evidence all along: a completed run with
-- at least one tool call that the gateway denied or held. This is why the ~10 stale rows
-- in the approvals queue exist, and after this they can be explained rather than retried.
UPDATE runs SET constrained = 1
WHERE status = 'ok'
  AND EXISTS (
    SELECT 1 FROM events
    WHERE events.trace_id = runs.trace_id
      AND events.kind = 'tool_call'
      AND (events.status IN ('denied', 'needs_approval') OR events.allowed = 0)
  );
