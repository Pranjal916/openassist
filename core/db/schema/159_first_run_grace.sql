-- The first-run grace (rt-31): the one session that made the instance's FIRST account may save what the first-run steps write without
-- typing the password again, for 30 minutes at most (`core/security/firstrun.py`). ONE ROW EVER: `id` is pinned to 1 and the grant is an
-- `INSERT OR IGNORE`, so no later account, sign-in or restart grants it again. It ends at `ends_ms`, or when `ended_ms` is set: the
-- steps finished or skipped (`setup.state` done) or that session signed out. A row is an id and times, never a credential.
CREATE TABLE IF NOT EXISTS first_run_grace (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  sid        TEXT NOT NULL CHECK (sid != ''),
  began_ms   INTEGER NOT NULL,
  ends_ms    INTEGER NOT NULL,
  ended_ms   INTEGER,
  uses       INTEGER NOT NULL DEFAULT 0,
  last_used  TEXT
);
