-- The read receipt could not follow the read, for a reason that was in the key.
--
-- `briefing_seen.briefing_day` is `TEXT PRIMARY KEY` (010_ui_prefs_and_briefing_seen) and `core/api/v1/owner.py`
-- writes `INSERT OR REPLACE`, so there is exactly ONE row per day and the last surface to
-- claim the day wins. 010_ui_prefs_and_briefing_seen's own comment on the `surface` column says it exists so that
-- the metric can show the answer is "always the CLI" if it is — and under a one-row-per-day
-- key that split is not merely unmeasured, it is IMPOSSIBLE to record: two surfaces reading
-- the same morning cannot both be on the record.
--
-- WHY THIS IS A NEW TABLE RATHER THAN THE OBVIOUS REBUILD. SQLite cannot ALTER a PRIMARY
-- KEY, so the textbook answer is the twelve-step rebuild — create, copy, DROP, RENAME. THIS
-- REPOSITORY FORBIDS THAT, and the rail is `tests/test_release.py::
-- test_every_migration_is_additive_only`: "an older release must be able to open a newer
-- database, or a rollback stops being a checkout." It is not a hypothetical. A deployed
-- instance can run many tags behind and upgrades by a human tap, so an older binary meeting a newer
-- database is ordinary, and a `DROP TABLE briefing_seen` would turn
-- every rollback into a restore-from-snapshot. The plan asked for the rebuild;
-- the rail refused it, and the rail is right. (Found the way it should be: the test went red
-- on the first draft of this file, which named `DROP TABLE`.)
--
-- SO: `briefing_seen` STAYS, exactly as it is, and keeps being written.
-- `core/shell/briefing_receipt.py::record` mirrors every receipt into it — one row per day,
-- last surface wins, which is all that table was ever able to say. Nothing in the tree READS
-- it any more; it exists so that a binary rolled back onto this database still finds its
-- unread badge and its read rate answering correctly rather than frozen at the moment of
-- the migration. `tests/test_briefing_receipt.py` pins that the mirror stays in step.
--
-- THE ATTRIBUTION COLUMN, AND WHY ITS DEFAULT IS `unverified` RATHER THAN `owner`.
-- `core/eval/usage.py` filtered runs on `sessions.attribution` and counted briefing receipts
-- three lines below with NO attribution filter at all: every receipt counted, whoever left
-- it, so a driven Playwright browser clicking "mark as read" raised the owner's own read
-- rate. This column closes that, and its DEFAULT is the fail-closed bucket on purpose —
-- a writer that does not say who it was is not the owner. `DEFAULT 'owner'` would mean the
-- way to inflate this meter is to forget a parameter, which is the exact shape of the defect
-- the column exists to close.
--
-- The backfill claims `owner` for the rows already on disk, and that is a statement about
-- two known rows rather than an inference rule: an existing database holds at most one
-- receipt, left by a human hand long before anything in this repository could drive
-- that button.
--
-- The CHECK list is `core.types.ATTRIBUTIONS` transcribed, which is a COPY; it is pinned
-- against the Python tuple by tests/test_briefing_receipt.py so the two cannot drift.

CREATE TABLE IF NOT EXISTS briefing_receipt (
  -- Unchanged in meaning from `briefing_seen`: the briefing's own day, not the moment it
  -- was opened. Reading Tuesday's briefing on Wednesday is still reading Tuesday's.
  briefing_day TEXT NOT NULL,
  -- 'app' (the home card), 'bell' (the notification panel), 'cli' (`openassist brief`) —
  -- `core/shell/briefing_receipt.py::SURFACES`, which is a closed set for a reason stated
  -- there.
  surface      TEXT NOT NULL,
  seen_ms      INTEGER NOT NULL,
  attribution  TEXT NOT NULL DEFAULT 'unverified'
               CHECK (attribution IN ('owner', 'smoke', 'test_poke', 'unverified')),
  PRIMARY KEY (briefing_day, surface)
);

INSERT OR IGNORE INTO briefing_receipt (briefing_day, surface, seen_ms, attribution)
     SELECT briefing_day, surface, seen_ms, 'owner' FROM briefing_seen;
