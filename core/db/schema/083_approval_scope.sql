-- How far the owner's tap reaches. NULL or 'once' spends it on the one call that paused;
-- 'run' ("Allow for this task") also admits a repeat of the same call, or a fetch to the same
-- host, for the rest of THAT run and nothing after it. The guard holds the repeat
-- (gateway/internal/policy/rungrants.go); the scope is inside `decided_mac`, so the room
-- cannot widen a one-shot by rewriting this column.
ALTER TABLE approvals ADD COLUMN scope TEXT;
