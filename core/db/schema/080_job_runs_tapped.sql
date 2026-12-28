-- Who pressed this occurrence, kept with the row instead of with the process.
-- Run-now used to fork a child and pass the answer on its command line; the clock
-- picks the row up now, and a column is how the answer survives the handover.
-- Default 0 is the safe direction: a row nobody can read must not read as tapped.
ALTER TABLE job_runs ADD COLUMN tapped INTEGER NOT NULL DEFAULT 0;
