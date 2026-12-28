-- HOW THE CLOCK'S TICKS ARE GOING, beside the pulse that says it is alive. A policy value that `load_jobs` checks strictly raises on every tick once
-- the file is broken while the daemon runs; the tick lands in the daemon's "one bad tick must not end the daemon" arm, the heartbeat stays alive and
-- no job runs, and only the daemon's log said so. The clock writes the outcome of each tick into its one pulse row so the console's schedule read, which
-- is another process, can say it: `tick_error` is the last failure's one bounded, redacted sentence (the key it names included), NULL while ticks go
-- well; `failed_ticks` counts the ticks that failed in a row, and a good tick resets it to 0; `ok_ms` is when a tick last went well, NULL until one has.
-- A row written before this holds 0 and NULL, which is "no failure recorded".
ALTER TABLE scheduler_pulse ADD COLUMN tick_error TEXT;
ALTER TABLE scheduler_pulse ADD COLUMN failed_ticks INTEGER NOT NULL DEFAULT 0;
ALTER TABLE scheduler_pulse ADD COLUMN ok_ms INTEGER;
