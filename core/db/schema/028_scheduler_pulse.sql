-- The scheduler says it is alive, instead of the screen assuming it.
--
-- `GET /api/v1/schedule` returned `next_ms` and the Automation screen rendered
-- "NEXT Aug 13, 07:00 AM" with nothing to qualify it. `next_ms` is a CRON CALCULATION, not
-- an observation: `next_after(job, now) if job.enabled else None`, where `enabled` is the
-- job's own config flag. Whether the daemon that would honour it is running was never asked
-- and never sent, so a stopped daemon and a healthy one rendered identically.
--
-- WHY A HEARTBEAT AND NOT A PID. This repo's largest defect class is trusting a proxy:
-- a pid is not a service; a process can be alive and not answering for three hours while
-- every indicator stays green; a supervised process can be running a two-releases-old binary.
-- A pid says a process was spawned. A row written at the top of each tick says the loop
-- that would fire your 07:00 briefing went round -- which is the actual claim the screen
-- makes. If the loop wedges inside a tick, the pulse goes stale and the screen says so;
-- that is the case a pid check gets wrong, and it is not hypothetical here.
--
-- ONE ROW, REPLACED. History belongs in `queue`, which already records every occurrence;
-- a growing pulse table would be a second, worse copy of it. The primary key is pinned to 1
-- so there is exactly one answer to "is it alive" and no way to read a stale sibling row.
-- Each instance has its own database, so one row is one instance by construction.
--
-- `pid` and `tick_s` are diagnostics, not the verdict. `tick_s` is here because the
-- staleness threshold has to be derived from the daemon's own cadence rather than a
-- constant that silently becomes wrong when the cadence changes -- a threshold nobody
-- recomputes has bitten this project before.

CREATE TABLE IF NOT EXISTS scheduler_pulse (
  id       INTEGER PRIMARY KEY CHECK (id = 1),
  beat_ms  INTEGER NOT NULL,
  pid      INTEGER,
  tick_s   REAL,
  jobs     INTEGER,
  started_ms INTEGER
);
