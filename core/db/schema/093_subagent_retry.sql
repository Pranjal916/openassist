-- A stuck light background task's one retry, and the link that says which task it retries.
--
-- `escalated_from` IS SET ON THE RETRY, never on the task that got stuck: the retry is an
-- ordinary sibling (same parent turn, same spawn call, same title) that the tree draws as
-- "retry of <title>", and the stuck task's own row stays exactly what it ended as.
--
-- ONE RETRY PER STUCK TASK IS THE SCHEMA'S RULE as well as the compare-and-swap's
-- (`core/subagents/tasks.create_escalation_row`): the partial unique index refuses a second
-- row naming the same stuck task, so a writer that skipped the CAS's own check — or two
-- deliveries racing in two processes — still cannot start a second retry.

ALTER TABLE runs ADD COLUMN escalated_from TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_runs_escalated_from
  ON runs(escalated_from) WHERE escalated_from IS NOT NULL;
