-- WHAT THE ANALYST FOUND, AND WHEN IT LAST LOOKED (docs/specs/analyst.md, core/jobs/analyst.py).
--
-- `findings` (047) is the triage detector's: a fingerprint, a severity and a headline, kept across nights.
-- The analyst's finding is another shape, the design record's closed schema `{what, evidence, tier,
-- suggested_action, source}`, so it has its own table rather than a second meaning for those columns.
-- ADDITIVE: a previous release opened against this database never reads these tables.
--
-- `analyst_runs` is one row per run: when it started and finished, how many rows it read from each log
-- (JSON `{log: rows}`), how many pages it sent, and its state. `error` is the run's one sentence on a
-- failure and NULL otherwise.
CREATE TABLE IF NOT EXISTS analyst_runs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  trace_id    TEXT,
  started_ms  INTEGER NOT NULL,
  finished_ms INTEGER,
  state       TEXT    NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'ok', 'failed')),
  rows_read   TEXT    NOT NULL DEFAULT '{}',
  pages_sent  INTEGER NOT NULL DEFAULT 0,
  error       TEXT
);

-- One row per finding. `evidence` is a JSON list of the row ids the rule read (`decisions:20261016:42`,
-- `job_runs:17`): a finding with no evidence is not a finding. `source` is `A` for a rule; `B` is the
-- model's and no phase writes it yet. `rule` is the rule's id, for the badge's title. `page` is what
-- happened to the page a critical earned: NULL (not paged), `sent`, `unset` (no ntfy address),
-- `capped` (past analyst.pages_per_night, kept as a finding only), `repeat` (already paged in the
-- window) or `failed: <why>`.
CREATE TABLE IF NOT EXISTS analyst_findings (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id           INTEGER NOT NULL REFERENCES analyst_runs(id),
  rule             TEXT    NOT NULL,
  what             TEXT    NOT NULL,
  evidence         TEXT    NOT NULL DEFAULT '[]',
  tier             TEXT    NOT NULL CHECK (tier IN ('critical', 'warning', 'note', 'model-only')),
  suggested_action TEXT    NOT NULL DEFAULT '',
  source           TEXT    NOT NULL DEFAULT 'A' CHECK (source IN ('A', 'B')),
  page             TEXT,
  created_ms       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_analyst_findings_run ON analyst_findings(run_id);
CREATE INDEX IF NOT EXISTS idx_analyst_findings_page ON analyst_findings(page, created_ms);

-- THE HEARTBEAT: one gauge row, moved by every run that finishes. A reader that finds `beat_ms` older
-- than a night, or no row, knows the analyst stopped; no pager reads this row yet.
CREATE TABLE IF NOT EXISTS analyst_heartbeat (
  id      INTEGER PRIMARY KEY CHECK (id = 1),
  beat_ms INTEGER NOT NULL,
  run_id  INTEGER
);
