-- A tool call's exit code and how long it ran, kept beside what it said.
--
-- `exit_code`: a `bash` call's exit code as the runner returned it, NULL on every other tool. `ran_ms`: the wall time the
-- tool itself took (`core/agent/toolbox.perform`, a plugin's room call), without the gate's decision before it; NULL on a call
-- that never ran. Both NULL on every row written before this migration, whose readers fall back to the `exit N` line
-- (`core/runs/record.exit_of`). On this side table rather than `events` for 085's reason. Read back by
-- `core/views/reads/trace.steps_of` and `core/sessions/transcript.work_by_trace`; the live `span` frame carries the same values.

ALTER TABLE tool_outputs ADD COLUMN exit_code INTEGER;
ALTER TABLE tool_outputs ADD COLUMN ran_ms INTEGER;
