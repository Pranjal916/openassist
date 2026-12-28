-- The hosts a plugin call's room could reach, kept beside what the call said.
--
-- A JSON list of exact hostnames on the output row of a plugin call (`mcp__<plugin>__<tool>`) that a room took, copied from the
-- spec that room was started from, so a plugin updated or removed later does not change what the call is remembered to have been
-- able to reach. It is where the call could have gone, not a log of what it sent. `[]` is a room with no network. NULL on every
-- other tool, on a call no room took (held, refused, or a room that never started), and on every row written before this
-- migration, none of which made a claim. On this side table rather than `events` for 085's reason. Read back by
-- `core/reads/trace.steps_of` onto the step as `hosts`; the live `span` frame carries the same list.

ALTER TABLE tool_outputs ADD COLUMN hosts TEXT;
