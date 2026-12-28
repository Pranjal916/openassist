-- One row per nudge attempt, so "the user ignored the pointer" and "the pointer never
-- reached a screen" stop being the same observation.
--
-- Until now `core/shell/nudge.py::send` returned a bare bool and every failure path
-- answered False identically — quiet hours, an empty body, hostd being unreachable, and
-- hostd reaching osascript and being told no all looked exactly like a nudge that was
-- never even attempted. `hostd_client.notify` compounded it by swallowing every exception
-- into that same False, and `core/jobs/builtin.py:120` threw even the bool away. Nothing
-- here READ that number either: `grep -rn nudge_attempt` over the whole tree at the start
-- of this slot exited 1.
--
-- `reason` is the closed set `core/loop/nudge_receipt.py::REASONS` — delivered,
-- quiet_hours, nothing_of_theirs, no_channel — asserted against
-- that tuple in Python rather than a CHECK constraint here, because the set is a product
-- decision this table should not have to be migrated to change.

CREATE TABLE IF NOT EXISTS nudge_attempt (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  attempted_ms INTEGER NOT NULL,
  reason       TEXT NOT NULL,
  title        TEXT NOT NULL DEFAULT '',
  subtitle     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_nudge_attempt_ms ON nudge_attempt(attempted_ms);
