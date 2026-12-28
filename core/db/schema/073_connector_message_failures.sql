-- One row per message this connector cannot read, so it is re-tried a few times and then
-- left alone.
--
-- WHAT THIS FIXES: gmail's job_runs read "N new, M could not be read" every morning, with the
-- same unreadable messages counted again each day. Those are not
-- new failures every morning. A message Google answers 404 for answers 404 tomorrow too,
-- and the sync re-fetched every one of them on every pass forever, because the only record
-- a failure left was `SyncReport.failed` — an in-memory list whose first THREE entries
-- reached `connector_state.last_error` and whose rest were discarded when the process
-- exited.
--
-- So the cost was paid daily and the knowledge was never kept: nothing could say "this
-- message has failed the same way six times", which is the sentence that separates a
-- transient 502 from a message that is genuinely gone from the account.
--
-- ATTEMPTS, NOT A BOOLEAN, and the reason is the transient case. A single 502 must not
-- quarantine a message the next pass would have fetched, so a row is written on the first
-- failure and only STOPS the message being asked for once it has failed on several
-- separate passes. The count is per PASS rather than per call: `sync._fetch_once_more`
-- already retries once inside a pass, and counting that would reach the ceiling in two
-- mornings instead of three.
--
-- A ROW IS DELETED THE MOMENT THE MESSAGE READS, which is what keeps this from being a
-- one-way door. A mailbox that was rate-limited for a week comes back on its own, and a
-- quarantine nothing ever leaves is a quarantine that eventually holds mail visible in the
-- mailbox and not findable here.
--
-- Keyed by (slug, message_id) rather than by slug: unlike `connector_state` and
-- `connector_backfill`, which hold one row per connector, this is a set whose size is the
-- number of unreadable items and is expected to stay small. `error` keeps the last one's
-- words, because "six times" without "saying what" is a count nobody can act on.

CREATE TABLE IF NOT EXISTS connector_message_failures (
  slug          TEXT    NOT NULL,
  message_id    TEXT    NOT NULL,
  first_seen_ms INTEGER NOT NULL,
  last_seen_ms  INTEGER NOT NULL,
  attempts      INTEGER NOT NULL DEFAULT 1,
  error         TEXT,
  PRIMARY KEY (slug, message_id)
);

CREATE INDEX IF NOT EXISTS idx_connector_message_failures_slug
  ON connector_message_failures(slug, attempts DESC);
