-- Why a tool call failed, kept beside what it said.
--
-- `reason` is one of `core/runs/record.TOOL_FAILURES` (exception, timeout, http_error,
-- not_run, search_refused, malformed_call) on the output row of a `tool_call` whose event
-- status is `error`, and NULL on every other row — a call that worked, and every row written
-- before this migration, which recorded every executed call `ok` and so has no reason to
-- backfill. On this side table rather than `events`, for 085's reason: `events` is the hot
-- table behind every ledger query and its columns arrive only by a named need
-- (`tests/test_migrations.EVENT_COLUMNS`). The sink writes both columns in the one insert, so
-- a failure's reason cannot outlive or predate its sentence (`looprecord.recorded` refuses a
-- failure with none). Read back by `core/reads/trace.steps_of` onto the step.

ALTER TABLE tool_outputs ADD COLUMN reason TEXT;
