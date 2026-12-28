-- The first guard that can be WRONG, and the shape that keeps it harmless.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).
--
-- Everything before this phase was deterministic: a rule fired or it did not, a
-- namespace matched or it did not, the fuzzer found a panic or it did not. The LLM
-- judge is the first thing in this system that can hold a confident opinion and be
-- mistaken, and the weekly jobs are the first code that wants to CHANGE the system
-- while nobody is watching. Both of those need somewhere to be recorded before they
-- are allowed to matter, which is what these four tables are.

-- ------------------------------------------------------------- proposals ------
--
-- The shape of "a job wants to change something". One concept, three producers
-- (security, curator, optimizer) plus the promotion gate, and exactly one way for a
-- change to reach reality: a human accepts it.
--
-- This is DESIGN.md's shadow-mode safety posture turned on the system's own
-- maintenance. The reason it matters more here than it looks: a weekly job runs
-- unattended, reads untrusted
-- content (notes, dependency metadata, CVE descriptions), and is therefore a prompt
-- injection's most attractive target in the whole control plane — it is the only
-- component whose *purpose* is to modify OpenAssist. If a job could apply its own
-- findings, "audit my dependencies" would be one poisoned advisory away from
-- "rewrite my routing policy". It cannot, because acceptance is a separate act by a
-- separate actor, and `decided_by` records which.
--
-- `body_path` points at a markdown document under ./data/proposals rather than
-- holding the text: proposals are meant to be read, diffed and kept, and a file is
-- better at all three than a TEXT column.
CREATE TABLE IF NOT EXISTS proposals (
  id          INTEGER PRIMARY KEY,
  created_ms  INTEGER NOT NULL,
  job         TEXT    NOT NULL,   -- security | curator | optimizer | promote | (a human)
  kind        TEXT    NOT NULL,   -- security | hygiene | routing | prompt | policy
  title       TEXT    NOT NULL,
  body_path   TEXT    NOT NULL,   -- ./data/proposals/<...>.md
  status      TEXT    NOT NULL,   -- pending | accepted | rejected | superseded
  trace_id    TEXT,               -- the run that produced it, so it has provenance
  cost        REAL    NOT NULL DEFAULT 0.0,  -- baseline_cost of producing it
  fingerprint TEXT,               -- dedupe key: same finding next week is not new
  decided_ms  INTEGER,
  decided_by  TEXT,               -- 'human' — a job may never write this
  note        TEXT
);

CREATE INDEX IF NOT EXISTS idx_proposals_status ON proposals(status, created_ms DESC);
-- A weekly job that re-proposes the same thing every week trains you to ignore it.
-- Partial index: only pending rows dedupe, so an accepted finding that genuinely
-- recurs later can be raised again.
CREATE UNIQUE INDEX IF NOT EXISTS idx_proposals_open_fingerprint
  ON proposals(job, fingerprint) WHERE status = 'pending' AND fingerprint IS NOT NULL;

-- ------------------------------------------------------ artifact reviews ------
--
-- Novel piece #3: content-hash-cached skill/tool security verdicts + CVE re-check.
--
-- The point is that a vetted artefact costs ZERO tokens to re-check. The hash IS the
-- key, because the review is a property of the content and nothing else — the same
-- bytes under a new name are the same artefact, and a renamed file is not a reason to
-- spend again.
--
-- DESIGN.md's maintenance-worker section names the hole in that argument honestly,
-- and this table is where it is closed:
-- a dependency that is compromised but UNCHANGED would never be re-flagged, because
-- its hash never moves. So `cve_checked_ms` is tracked separately from `reviewed_ms`.
-- The content review is hash-triggered; the vulnerability check is TIME-triggered and
-- feed-triggered, and the two must not be conflated or the cache silently becomes a
-- blindfold.
CREATE TABLE IF NOT EXISTS artifact_reviews (
  hash           TEXT PRIMARY KEY,   -- sha256 of the content, lowercase hex
  kind           TEXT NOT NULL,      -- dep | policy | prompt | skill | tool_manifest
  name           TEXT NOT NULL,      -- last name it was seen under (informational)
  version        TEXT,               -- for deps: the pinned version, for the CVE query
  ecosystem      TEXT,               -- PyPI | Go | npm — OSV's vocabulary
  verdict        TEXT NOT NULL,      -- ok | concern | unknown
  findings       TEXT,               -- what the review said, human-readable
  reviewed_ms    INTEGER NOT NULL,
  model          TEXT,               -- who reviewed it (a local model, or 'static')
  cost           REAL DEFAULT 0.0,
  cve_checked_ms INTEGER,            -- time-triggered, NOT hash-triggered
  cve_verdict    TEXT,               -- clear | vulnerable | unknown (offline/unlisted)
  cve_findings   TEXT
);

CREATE INDEX IF NOT EXISTS idx_artifact_reviews_kind ON artifact_reviews(kind, name);
CREATE INDEX IF NOT EXISTS idx_artifact_reviews_cve  ON artifact_reviews(cve_checked_ms);

-- ------------------------------------------------------------ eval runs -------
--
-- One row per eval invocation, so quality has a TREND and not just a pass/fail at the
-- moment someone happened to look. `passed`/`total` are the deterministic assertions
-- (the hard gate, unchanged since early on); `judge_score` is the stochastic quality signal
-- kept deliberately in its own columns.
--
-- They are separate on purpose and must stay separate. A stochastic scorer that can
-- veto a change is a flaky test with authority: it fails a good change often enough
-- that you learn to re-run it until it passes, at which point the gate has taught you
-- to bypass gates. Deterministic assertions block. The judge reports.
--
-- `judge_agreement` is the judge grading ITSELF against a hand-labelled set, carried
-- on every row because a judge's accuracy is a property of the model and the prompt,
-- both of which change — a lesson learned early, that a prompt written
-- against intuition rather than against the model produced a reviewer that challenged
-- everything and meant nothing.
CREATE TABLE IF NOT EXISTS eval_runs (
  id              INTEGER PRIMARY KEY,
  ts              INTEGER NOT NULL,
  suite           TEXT    NOT NULL,   -- golden | judged | promote:<what>
  mode            TEXT    NOT NULL,   -- offline | live
  passed          INTEGER NOT NULL,
  total           INTEGER NOT NULL,
  judge_score     REAL,               -- mean normalised score, 0..1, NULL if not run
  judge_model     TEXT,
  judge_agreement REAL,               -- calibration against the labelled set, 0..1
  baseline_ref    TEXT,               -- what it was compared against
  verdict         TEXT    NOT NULL,   -- pass | regression | improvement | advisory
  trace_id        TEXT,
  detail          TEXT
);

CREATE INDEX IF NOT EXISTS idx_eval_runs_ts ON eval_runs(ts DESC);

-- ---------------------------------------------------------- judge scores ------
--
-- Per-task detail behind an `eval_runs` row. Kept because an aggregate quality score
-- that dropped is useless without knowing WHICH task dropped, and because the bias
-- probes (an honesty check) live here too: the same output scored under a flipped
-- rubric order, or padded with filler, is stored as its own row with `probe` set. A
-- judge that scores the padded variant higher is a judge that will push every prompt
-- in this system toward waffle, and that is worth catching in a table rather than in
-- six months of drift.
CREATE TABLE IF NOT EXISTS judge_scores (
  id           INTEGER PRIMARY KEY,
  eval_run_id  INTEGER REFERENCES eval_runs(id),
  task         TEXT    NOT NULL,
  score        REAL    NOT NULL,   -- 0..max_score
  max_score    REAL    NOT NULL,
  verdict      TEXT    NOT NULL,   -- pass | fail | unavailable
  expected     TEXT,               -- the label, when this is a calibration item
  reason       TEXT,
  model        TEXT,
  ms           INTEGER,
  probe        TEXT                -- NULL | order_flipped | padded
);

CREATE INDEX IF NOT EXISTS idx_judge_scores_run ON judge_scores(eval_run_id);
