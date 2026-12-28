-- Whose conversation is this: the owner's, or the control plane's own work.
--
-- THE DEFECT THIS EXISTS FOR: release smoke tests fill the conversation list —
-- one per release forever, because every release POSTs a turn
-- to the instance to prove the build can actually do something. Their titles all read
-- `Use your Bash tool to run exactly this command, then re…`, which is the smoke prompt's
-- own first line, so the conversation rail filled with identical rows of a prompt
-- addressed to a model. Worse than untidy: `GET /sessions` caps at 50, so the owner's real
-- conversations could fall past the cap and be reachable only by search.
--
-- THE NAME IS BORROWED ON PURPOSE, not invented. `events.overhead` (migration 051) already
-- draws exactly this line and states the test: ask whether a competent person with
-- a plain chat client and no control plane would have this in their day. They never run a
-- release smoke test. `core/security/metered.PURPOSES` decides it per job, once, for the
-- same reason this column is one column: two places deciding the same thing is how they
-- come to disagree. Same word, same meaning, same default — ABSENT MEANS THE OWNER'S,
-- which is what every row written before this migration is.
--
-- THE BACKFILL IS NARROW AND IS THE ONLY DATA THIS MIGRATION TOUCHES. It marks rows whose
-- title begins with the smoke prompt's exact first clause AND that came in by the compat
-- door, which is the only door the smoke test uses. Both halves are required: the string
-- alone would catch a person who pasted the prompt to see what it did, and the door alone
-- would catch every Open WebUI conversation, which are somebody's real ones. Nothing else
-- is guessed — a machine conversation that predates this column and does not match stays
-- the owner's, because inventing a rule wide enough to catch it would also hide the owner's.
--
-- A database that never ran a release smoke test matches no row, which is the control.

ALTER TABLE sessions ADD COLUMN overhead INTEGER NOT NULL DEFAULT 0;

UPDATE sessions SET overhead = 1
 WHERE source = 'openai'
   AND title LIKE 'Use your Bash tool to run exactly this command%';
