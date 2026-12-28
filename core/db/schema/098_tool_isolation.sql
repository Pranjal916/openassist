-- Whether a `bash` call ran behind a real isolation boundary, kept beside what it said.
--
-- 1 or 0 on the output row of a `bash` call (the compose driver always writes 0), NULL on
-- every other tool and on every row written before this migration, which made no claim.
-- On this side table rather than `events` for 085's reason. Read back by
-- `core/reads/trace.steps_of` onto the step, the live `span` frame carries the same value.

ALTER TABLE tool_outputs ADD COLUMN isolated INTEGER;
