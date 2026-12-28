-- THE ANALYST'S WEEKLY NEGATIVE CONTROLS (docs/specs/analyst.md, core/jobs/analyst_controls.py).
--
-- Once a week the controls job copies the day's rows, plants three faults in the copy (a chain break, an
-- unknown principal, one forbidden egress) and counts how many the analyst's rules and model flagged. One
-- row per run: `run_ms` when it ran, `seeded` how many faults it planted, `caught` how many produced a
-- finding, `total` how many it set out to plant (the "of" in "2 of 3"), `missed` the JSON list of the rule
-- names whose fault went unflagged, and `duration_ms` how long it took. A run that raises writes no row.
-- The run writes this table and no other: the copy is never stored, and no finding, page or heartbeat is
-- made from it. ADDITIVE: a previous release opened against this database never reads it.
CREATE TABLE IF NOT EXISTS analyst_controls (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  trace_id    TEXT,
  run_ms      INTEGER NOT NULL,
  seeded      INTEGER NOT NULL,
  caught      INTEGER NOT NULL,
  total       INTEGER NOT NULL,
  missed      TEXT    NOT NULL DEFAULT '[]',
  duration_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analyst_controls_run ON analyst_controls(run_ms);
