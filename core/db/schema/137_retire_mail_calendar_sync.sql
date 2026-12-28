-- The built-in Gmail and Calendar sync is retired (the Google Workspace plugin covers mail and calendar). This drops what only
-- it wrote: its sync cursors, its backfill checkpoint, the per-message failure quarantine, and the scheduled-run rows of its `mail` and `calendar`
-- jobs (and the backfill's gap step, `mail_backfill`), which no schedule entry names any more.
--
-- It touches no note and nothing in memory: the notes the sync filed under `sources/` stay as they are, and so do the `runs` and `events` rows of
-- its past passes, which are the spend ledger.
DROP TABLE IF EXISTS connector_state;
DROP TABLE IF EXISTS connector_backfill;
DROP TABLE IF EXISTS connector_message_failures;
DELETE FROM job_runs WHERE job IN ('mail', 'calendar', 'mail_backfill');
