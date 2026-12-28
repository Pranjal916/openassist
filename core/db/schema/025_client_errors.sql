-- 025 — what the browser could never tell us.
--
-- The server has an event log, a run table, an audit trail and six health pills. The browser
-- had a console. So a render throw blanked the app and nothing anywhere knew: no boundary, no
-- window.onerror, no endpoint, and `lib/stream.tsx`'s "live stream dropped" warning firing on
-- every restart into a console nobody was reading.
--
-- ADDITIVE ONLY, like every migration here. One new table, no changes to existing ones.
--
-- NOT IN `events`, and the reason is the multiplier. `events` is the ledger the efficiency
-- number is computed from — every row is a model call or a tool call with a cost — and putting
-- browser exceptions in it would put rows with no tokens and no price into a denominator that
-- exists to divide by them. Same argument that keeps runbus progress frames out (core/runbus.py).
CREATE TABLE IF NOT EXISTS client_errors (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  ts               INTEGER NOT NULL,
  -- render | window | promise | stream. Which mechanism caught it, because they see different
  -- failures: a boundary sees the render tree, the window handlers see everything else.
  kind             TEXT    NOT NULL,
  message          TEXT    NOT NULL,
  stack            TEXT,
  -- Where in the app, as the reporter understood it: a view name for a render error, a
  -- file:line for a window error.
  where_at         TEXT,
  component_stack  TEXT,
  -- The route the browser was on. A stack trace through a minified bundle is far less useful
  -- than knowing the owner was on /runs when it happened.
  url              TEXT,
  user_agent       TEXT
);

-- Triage asks "what broke in the last hour", so the index is on time.
CREATE INDEX IF NOT EXISTS idx_client_errors_ts ON client_errors(ts);
