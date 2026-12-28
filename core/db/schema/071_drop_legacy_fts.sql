-- The legacy FTS index goes. This is the deliberate decision 023 asked for, written down.
--
-- 023 could not add a column to `notes_fts` (FTS5 has no ALTER), so it built `notes_fts2`
-- beside it, moved `search()` onto the new table, and kept the old one "as a rollback-only
-- artifact" — with the note that "REMOVING `notes_fts` LATER IS A DELIBERATE DECISION, NOT
-- A CLEANUP", to be made once the rollback window for every release that reads it had passed.
--
-- It has. Nothing reads `notes_fts` — `grep -rn "notes_fts\b" core tests | grep -v
-- notes_fts2` finds only 004 (which made it) and 023 (which explains it) — and no release
-- since 023 has queried it. What it costs is real: every INSERT, UPDATE and DELETE on
-- `notes` fires two sets of FTS triggers and maintains two indexes over the same content,
-- on a large table.
--
-- Rollback stays a checkout. An older binary opening this database never queries
-- `notes_fts`, and with 004's triggers gone there is no trigger left that names a table
-- which no longer exists — so its writes to `notes` succeed exactly as before.
-- `tests/test_release.py` exempts this file from the additive-only rule by name, with this
-- paragraph as the reason.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).

DROP TRIGGER IF EXISTS notes_ai;
DROP TRIGGER IF EXISTS notes_ad;
DROP TRIGGER IF EXISTS notes_au;
DROP TABLE IF EXISTS notes_fts;
