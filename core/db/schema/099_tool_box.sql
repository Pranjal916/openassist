-- Which session box ran a `bash` call, kept beside what it said.
--
-- The box's id (16 lowercase hex digits, minted by boxd) on the output row of a `bash` call that
-- ran in a box, NULL on every other tool, on a call that ran on the compose or host lane, and on
-- every row written before this migration. On this side table rather than `events` for 085's
-- reason. Read back by `core/reads/trace.steps_of` onto the step as `box`; the live `span` frame
-- carries the same value.

ALTER TABLE tool_outputs ADD COLUMN box TEXT;
