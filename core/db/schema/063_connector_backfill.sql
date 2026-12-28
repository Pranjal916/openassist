-- The Gmail history backfill's own checkpoint, kept OUT of `connector_state`
-- on purpose. `connector_state.cursor` is the DAILY incremental sync's Gmail `historyId` —
-- opaque, provider-owned, and it expires in about a week (053's own header). The backfill
-- reaches years back, which `historyId` cannot do at all, so it walks Gmail's SEARCH index
-- instead (`before:<unix-seconds>`, which has no retention limit) and needs a checkpoint of
-- its own kind: a timestamp this code owns and only ever moves backward. Sharing one row
-- with the daily sync would mean one process's checkpoint write can clobber the other's —
-- the daily job would lose its `historyId` and full-resync unnecessarily, or the backfill
-- would inherit a cursor shape it cannot parse — so this is a second table, not a second
-- column.
--
-- `frontier_ms` is the oldest boundary confirmed synced so far, NULL on a connector that has
-- never run a backfill chunk (the code bootstraps it from `MIN(notes.created_ts)` the first
-- time, so a mailbox already holding the newest N messages does not re-fetch them). `done`
-- is set once a chunk asks Gmail's index for anything older and gets back nothing — the DB
-- fact this migration exists to make readable. `messages_written` accumulates like
-- `connector_state.notes_written` does, for the same reason: a person watching the number
-- climb between chunks is how a running backfill is told apart from a stuck one.
--
-- One row per connector slug even though only `gmail` has a backfill today, matching
-- `connector_state`'s own shape: a second connector that ever needs a historical pull gets
-- this table for free rather than a new migration.

CREATE TABLE IF NOT EXISTS connector_backfill (
  slug             TEXT PRIMARY KEY,
  frontier_ms      INTEGER,
  done             INTEGER NOT NULL DEFAULT 0,
  messages_written INTEGER NOT NULL DEFAULT 0,
  last_run_ms      INTEGER,
  last_error       TEXT
);
