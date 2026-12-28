-- A subagent is an ordinary run with a parent link, and a thread row that says it is one.
--
-- THE LINK LIVES ON THE CHILD'S OWN `runs` ROW, which keeps the parent's `conversation_id`
-- on purpose: delete, cost, Activity and approvals all find a conversation's work through
-- that column, so a child that dropped it would escape every one of them. What must NOT see
-- a child reads `parent_trace_id IS NULL` (`core/shell/inflight.py`), never a missing link.
--
-- `depth` is a number rather than a flag so the nesting limit is one constant
-- (`core/subagents/tasks.MAX_DEPTH`) and never a schema change. `title`, `effort` and
-- `route_why` are what the tree and the report bubble show: what the parent called the task,
-- how hard it asked for, and why the route answered.
--
-- `began_ms` IS WHAT "NEVER STARTED" MEANS, and `started_ts` cannot be it: `queue_run` stamps
-- that column NOT NULL the moment a run is named. A subagent's worker writes `began_ms` in the
-- one compare-and-swap that commits it to running (`runbus.launch`, after its slot), so a
-- `queued` row with a stop on it and `began_ms IS NULL` is one no thread will ever start —
-- the only queued row `core/loop/cancel.py` may settle `cancelled` itself, because
-- `start_run`'s UPSERT would resurrect any other.
--
-- `anchor_message_id` IS WHERE A RUN'S OUTPUT HANGS IN THE THREAD: a foreground turn's own
-- question (written as the run is named, `runbus.queue_run`), copied onto each subagent by
-- the spawn. A report is appended at the tip of the branch below its anchor — never under
-- whatever the owner happens to be looking at when the task ends, which would fork the tree
-- at that node and move the owner's view.
--
-- `messages.kind` is NULL for every ordinary row and 'subagent' for a row the door wrote for
-- a background task (its report, or its approval card). A column rather than a status
-- because a subagent row still wears the ordinary statuses — `needs_approval` is what
-- `sessions.settle_turn` rewrites by trace, unchanged — and every reader of the thread
-- decides deliberately whether it wants these rows (`core/subagents/tasks.py` lists which).

ALTER TABLE runs ADD COLUMN parent_trace_id TEXT;
ALTER TABLE runs ADD COLUMN parent_span_id TEXT;
ALTER TABLE runs ADD COLUMN depth INTEGER NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN title TEXT;
ALTER TABLE runs ADD COLUMN effort TEXT;
ALTER TABLE runs ADD COLUMN route_why TEXT;
ALTER TABLE runs ADD COLUMN began_ms INTEGER;
ALTER TABLE runs ADD COLUMN anchor_message_id INTEGER;
CREATE INDEX IF NOT EXISTS idx_runs_parent ON runs(parent_trace_id);

ALTER TABLE messages ADD COLUMN kind TEXT;
