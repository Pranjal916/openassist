-- The scheduler's durable queue, what a human is actually approving, and the
-- rate-limit window, which is what a provider plan meters.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).

-- ------------------------------------------------------- the durable queue ----
--
-- One row per *scheduled occurrence*, not per attempt. `UNIQUE (job, scheduled_for)`
-- is the whole correctness argument for the daemon: the tick loop runs every few
-- seconds and recomputes what is due, so without that constraint a slow job would be
-- started again on the next tick, and a job that ran at 07:00 would run again at
-- 07:00:20. With it, a tick is idempotent and the queue is the source of truth for
-- "did this occurrence happen".
--
-- It also gives the honest answer to the failure mode this phase exists for: a
-- machine that slept through 07:00 has a row saying so, with a reason, instead of
-- silence that looks identical to success.
CREATE TABLE IF NOT EXISTS job_runs (
  id            INTEGER PRIMARY KEY,
  job           TEXT    NOT NULL,      -- name from config/schedule.json
  scheduled_for INTEGER NOT NULL,      -- ms epoch: the occurrence this row IS
  started_ts    INTEGER,
  finished_ts   INTEGER,
  trace_id      TEXT,                  -- the run it became; NULL if it never ran
  status        TEXT    NOT NULL,      -- queued | running | ok | failed | skipped
                                       -- | deferred | needs_approval | cancelled
  attempt       INTEGER NOT NULL DEFAULT 1,
  reason        TEXT,                  -- why it was skipped, deferred, or failed
  UNIQUE (job, scheduled_for)
);

CREATE INDEX IF NOT EXISTS idx_job_runs_status ON job_runs(status);
CREATE INDEX IF NOT EXISTS idx_job_runs_job    ON job_runs(job, scheduled_for DESC);

-- Which job produced a run, so the trace tree and the ledger can tell "you asked for
-- this" apart from "it happened while you were asleep". NULL for interactive runs.
ALTER TABLE runs ADD COLUMN job TEXT;

-- ------------------------------------------ what you are actually approving ----
--
-- An earlier approval queue told you the tool name, the rule, and a
-- sentence saying the tool is irreversible — and never the arguments. On the Claude
-- path they were not recorded anywhere at all. A one-tap approval that does not show
-- you the command is a rubber stamp, so the gateway now writes a bounded, redacted
-- digest of the tool input and it lands here.
--
-- The critic columns are for the critic pass (see DESIGN.md's multi-agent-discipline
-- section): a cheap local model's opinion, attached
-- to the row for the human to read. `critic_verdict` is 'concur' | 'challenge' |
-- 'unavailable' — never 'approved'. The critic annotates; it has no authority, and
-- when it cannot run the approval still queues (a critic that blocks approvals when
-- Ollama is down is a denial of service on your own queue).
ALTER TABLE approvals ADD COLUMN input_digest   TEXT;
ALTER TABLE approvals ADD COLUMN critic_verdict TEXT;
ALTER TABLE approvals ADD COLUMN critic_reason  TEXT;
ALTER TABLE approvals ADD COLUMN critic_model   TEXT;
ALTER TABLE approvals ADD COLUMN critic_ms      INTEGER;

-- --------------------------------------------------------- the plan window ----
--
-- Under a rate-limited plan the marginal dollar can be zero, so `actual_cost` is not the
-- scarce resource — the rate-limit window is. An overnight job that burns it leaves
-- you throttled at 09:00, which is a real cost that no dollar column shows.
--
-- Measured directly rather than assumed: the CLI emits `rate_limit_event` on
-- EVERY run, not only near a limit, carrying its own window boundary
-- (`resetsAt`, unix seconds) and `rateLimitType` ('five_hour'). So the window is not
-- a rolling sum we invent — it is the vendor's own boundary, and `resets_at` is the
-- natural primary key for one.
--
-- `observed_cost` is what makes the ceiling a measurement instead of a guess: when a
-- window is first reported as anything other than 'allowed', we record what it had
-- accumulated at that moment. Enough of those and the guard stops being a constant
-- someone picked.
CREATE TABLE IF NOT EXISTS rate_limit_windows (
  resets_at      INTEGER PRIMARY KEY,  -- unix SECONDS, exactly as the CLI reports it
  limit_type     TEXT,                 -- five_hour | ...
  status         TEXT,                 -- allowed | whatever a throttle reports
  overage_status TEXT,                 -- 'rejected' here means no metered spillover
  first_seen_ms  INTEGER NOT NULL,
  last_seen_ms   INTEGER NOT NULL,
  throttled_ms   INTEGER,              -- when status first stopped being 'allowed'
  observed_cost  REAL                  -- window's baseline_cost at that moment
);

CREATE INDEX IF NOT EXISTS idx_rate_limit_windows_seen ON rate_limit_windows(last_seen_ms DESC);
