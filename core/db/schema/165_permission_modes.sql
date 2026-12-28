-- Manual, Accept edits, Plan and Auto: the conversation's permission mode.
--
-- `sessions.mode` (108) keeps its CHECK of three words and now holds only what the loop reads, `plan` or `act`
-- (`core.loop.mode.stored`); a table with seven references is not rebuilt to widen a CHECK. The conversation's own mode is
-- this column. NULL is a row older than this migration, read through `mode` (`plan`, else Manual: `act` and `ask` were today's
-- asks and more). `runs.mode` needs nothing: the loop holds only for an unapproved plan, and the widening modes are the
-- sentinel's, bound at the turn's mint from the owner's own request, never read from this database (the agent writes it).
ALTER TABLE sessions ADD COLUMN permission_mode TEXT
  CHECK (permission_mode IS NULL OR permission_mode IN ('manual', 'accept_edits', 'plan', 'auto'));
