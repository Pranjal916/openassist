-- The A/B bench, so the headline number stops being an assertion.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).
--
-- The efficiency multiplier has been computable since the start and meaningless since the
-- start, because the only runs in the database were gate probes. DESIGN.md's
-- efficiency-metric section always said the cost side is exact and the WORK side is the
-- soft part — so this is where the work side gets built, and it is built as a comparison
-- rather than a claim: the same tasks, run two ways, with quality scored by the judge so
-- that "cheaper" cannot be reported as "better" when it is worse.

CREATE TABLE IF NOT EXISTS bench_runs (
  id          INTEGER PRIMARY KEY,
  ts          INTEGER NOT NULL,
  suite       TEXT NOT NULL,
  mode        TEXT NOT NULL,        -- live | offline
  tasks       INTEGER NOT NULL,
  -- Arm A is "a competent person on a flat-rate Claude plan and no control plane": one
  -- sensible model for everything, full context every time, no compile, no routing, no
  -- retrieval, no caching discipline. Recorded on the row because the definition IS the
  -- argument — a bench whose baseline is a strawman proves nothing, and the only defence
  -- against that is writing the baseline down where it can be argued with.
  naive_tier  TEXT NOT NULL,
  naive_value REAL NOT NULL DEFAULT 0,   -- market value of arm A
  naive_pass  INTEGER NOT NULL DEFAULT 0,
  naive_tokens INTEGER NOT NULL DEFAULT 0,
  assistant_value REAL NOT NULL DEFAULT 0,  -- market value of arm B
  assistant_pass  INTEGER NOT NULL DEFAULT 0,
  assistant_tokens INTEGER NOT NULL DEFAULT 0,
  assistant_local INTEGER NOT NULL DEFAULT 0,   -- tasks that never left the box
  assistant_cache REAL,                          -- cache-read share, arm B
  judge_model TEXT,
  judge_agreement REAL,                       -- the judge's own calibration at the time
  detail      TEXT
);

CREATE INDEX IF NOT EXISTS idx_bench_runs_ts ON bench_runs(ts DESC);

-- One row per task per arm, so a headline can always be taken apart. A bench you cannot
-- decompose is a bench you cannot trust — "11x cheaper" is only interesting if you can
-- see which task drove it and whether that task's answer was any good.
CREATE TABLE IF NOT EXISTS bench_results (
  id           INTEGER PRIMARY KEY,
  bench_run_id INTEGER NOT NULL REFERENCES bench_runs(id),
  arm          TEXT NOT NULL,        -- naive | assistant
  task         TEXT NOT NULL,
  trace_id     TEXT,
  status       TEXT,
  adapter      TEXT,
  model        TEXT,
  tier         TEXT,
  local_only   INTEGER NOT NULL DEFAULT 0,
  value        REAL NOT NULL DEFAULT 0,   -- baseline_cost: what this was worth at market
  paid         REAL NOT NULL DEFAULT 0,   -- actual_cost: what it really cost
  tokens_in    INTEGER NOT NULL DEFAULT 0,
  tokens_out   INTEGER NOT NULL DEFAULT 0,
  cache_read   INTEGER NOT NULL DEFAULT 0,
  latency_ms   INTEGER NOT NULL DEFAULT 0,
  score        REAL,                      -- judge score, 0..4
  verdict      TEXT,                      -- pass | fail | unavailable
  reason       TEXT,
  output       TEXT
);

CREATE INDEX IF NOT EXISTS idx_bench_results_run ON bench_results(bench_run_id, arm);
