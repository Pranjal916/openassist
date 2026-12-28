-- Migration 001 — the canonical event schema.
--
-- `events` matches CLAUDE.md EVENT SCHEMA exactly, column for column. It powers the
-- dashboard, budgets, the curator, the audit log, AND the efficiency ledger, so its
-- shape is frozen: add columns only via a new numbered migration + a schema_version bump.

CREATE TABLE IF NOT EXISTS schema_version (
  version     INTEGER PRIMARY KEY,
  applied_at  INTEGER NOT NULL,
  name        TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
  id            INTEGER PRIMARY KEY,
  trace_id      TEXT,
  span_id       TEXT,
  parent_id     TEXT,
  ts            INTEGER,
  kind          TEXT,      -- model_call | tool_call
  provider      TEXT,
  model         TEXT,
  tier          TEXT,
  tokens_in     INTEGER,   -- UNCACHED input only; total input = + cache_read + cache_write
  tokens_out    INTEGER,
  cache_read    INTEGER,
  cache_write   INTEGER,
  actual_cost   REAL,      -- what we truly paid. 0.0 marginal on a flat-rate plan.
  baseline_cost REAL,      -- same work at the reference price book. The ledger numerator.
  tool          TEXT,
  ns            TEXT,
  allowed       INTEGER,
  latency_ms    INTEGER,
  status        TEXT
);

-- The trace-level record. `events` has nowhere to put the task text, the caps a run
-- was given, or its final disposition, and event-log replay (the design doc's
-- durable-execution section) needs a run to resume. Approved as part of the Phase 0 plan.
CREATE TABLE IF NOT EXISTS runs (
  trace_id           TEXT PRIMARY KEY,
  task               TEXT    NOT NULL,
  ns                 TEXT    NOT NULL,
  tier               TEXT    NOT NULL,
  adapter            TEXT    NOT NULL,
  started_ts         INTEGER NOT NULL,
  ended_ts           INTEGER,
  status             TEXT    NOT NULL,
  cap_max_tokens     INTEGER,
  cap_max_tool_calls INTEGER,
  cap_max_wall_s     REAL,
  output             TEXT
);

CREATE INDEX IF NOT EXISTS idx_events_trace ON events(trace_id);
CREATE INDEX IF NOT EXISTS idx_events_ts    ON events(ts);
CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_ts);
