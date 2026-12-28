-- The credential boundary, the gateway, and the approval pause.
--
-- `events` is UNCHANGED and stays at exactly 20 columns (CLAUDE.md EVENT SCHEMA).
-- The gateway's verdict needs no new column: `allowed` and `status` already exist, and
-- the tool span's `span_id` is the CLI's own `tool_use_id`, which the gateway also
-- sees — so an audit line joins onto the event row with nothing added.

-- Resume after an approval needs the CLI session to resume INTO (`claude --resume`).
-- Captured now, used later, because a session id you did not record at the time is
-- not recoverable afterwards.
ALTER TABLE runs ADD COLUMN session_id TEXT;

-- What the run was allowed to reach, recorded per run rather than inferred from the
-- policy file later — the policy file changes, the history should not.
ALTER TABLE runs ADD COLUMN policy_version INTEGER;

-- The approval queue (shadow mode). One row per irreversible action the gateway
-- stopped. `decided_at IS NULL` is the pending set.
CREATE TABLE IF NOT EXISTS approvals (
  id          INTEGER PRIMARY KEY,
  trace_id    TEXT NOT NULL,
  span_id     TEXT,               -- = the CLI's tool_use_id, joins to events.span_id
  ns          TEXT,
  tool        TEXT,
  rule        TEXT,               -- which gateway rule asked for a human
  reason      TEXT,
  requested_at INTEGER NOT NULL,
  decided_at  INTEGER,
  decision    TEXT,               -- approved | denied | expired
  decided_by  TEXT
);

CREATE INDEX IF NOT EXISTS idx_approvals_pending ON approvals(decided_at) WHERE decided_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_approvals_trace   ON approvals(trace_id);

-- Which audit files have been folded into `events` already, so ingest is incremental
-- and idempotent rather than re-reading every line every time.
CREATE TABLE IF NOT EXISTS audit_cursor (
  file        TEXT PRIMARY KEY,
  lines_read  INTEGER NOT NULL DEFAULT 0,
  updated_at  INTEGER NOT NULL
);
