-- Walls back for a database that ran the FIRST 145. That file dropped `memory_shared` and added `memory_sealed` at 0, so every area on such a database came out open with no record of which
-- had been walled (before 145 was corrected in place). `schema_version` is the only trace: 145 was applied before the correction reached master, at the instant below
-- (epoch milliseconds). A database whose 145 is older than that is sealed here as the corrected 145 would have, for every space it holds: a layout row at 0 goes to 1 and a
-- space with no row gets one. The corrected 145 sealed every area that was not shared, and "shared" is the one thing the first file threw away, so an area the owner had opened comes out sealed too: they open
-- it again on the Memory tab. Sealing too much is the safe error.
--
-- LIMITS. A database whose 145 is newer (every fresh one, every one that ran the corrected file) is untouched, so an area its owner opened since stays open. A database that applied the corrected
-- 145 from its branch before the merge also counts as old, and its areas the owner had opened come out sealed. Nothing here can tell a stale branch build run after the instant from the corrected file.
UPDATE space_layouts SET memory_sealed = 1
 WHERE memory_sealed = 0 AND (SELECT applied_at FROM schema_version WHERE version = 145) < 1794723807000;
INSERT INTO space_layouts (space, hide, title, memory_sealed, updated_ms)
  SELECT name, '[]', NULL, 1, CAST(strftime('%s', 'now') AS INTEGER) * 1000 FROM spaces
   WHERE name NOT IN (SELECT space FROM space_layouts) AND (SELECT applied_at FROM schema_version WHERE version = 145) < 1794723807000;
