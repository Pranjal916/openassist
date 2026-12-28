-- WHICH LEG OF A BACKGROUND TASK A THREAD ROW REPORTS. A task is resumed after each card, and each leg end is one
-- `kind = 'subagent'` row (`core.subagents.delivery`). A leg was told apart by counting the task's rows, so a leg that
-- was never written (its report deferred behind a turn, then the run resumed under it) shifted every later leg, and
-- the next report of the same leg was written twice. The leg is now the row's own key: `leg` is the run's
-- `resumed_count` when the leg ended, NULL on every other row, and one row per `(trace_id, leg)` is a constraint.
-- Rows written before this are numbered in the order they were written, which is the count they were keyed by.
-- The newest row of a task is numbered by the run's own leg instead when it is that leg's report, so a task that
-- lost an earlier leg is not seen as owing its last one again (the door's catch-up would write it twice): the run
-- has ended (not `queued` or `running`) with the status the row wears, the row was written after that end, and
-- the run's leg is at least the row's place, which keeps every number in the task distinct.
ALTER TABLE messages ADD COLUMN leg INTEGER;
UPDATE messages SET leg = (SELECT COUNT(*) FROM messages earlier
                            WHERE earlier.trace_id = messages.trace_id AND earlier.kind = 'subagent' AND earlier.id < messages.id)
 WHERE kind = 'subagent';
UPDATE messages SET leg = (SELECT COALESCE(r.resumed_count, 0) FROM runs r WHERE r.trace_id = messages.trace_id)
 WHERE kind = 'subagent'
   AND id = (SELECT MAX(m.id) FROM messages m WHERE m.trace_id = messages.trace_id AND m.kind = 'subagent')
   AND EXISTS (SELECT 1 FROM runs r WHERE r.trace_id = messages.trace_id
                 AND r.status NOT IN ('queued', 'running') AND r.status = messages.status
                 AND messages.created_ms >= COALESCE(r.ended_ts, 0)
                 AND COALESCE(r.resumed_count, 0) >= (SELECT COUNT(*) FROM messages m
                                                       WHERE m.trace_id = messages.trace_id AND m.kind = 'subagent') - 1);
CREATE UNIQUE INDEX idx_messages_subagent_leg ON messages (trace_id, leg) WHERE kind = 'subagent';
