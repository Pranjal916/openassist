-- Goals and ideas: the strip on Today that says what the owner is working toward and what might be worth a look.
--
-- A goal is a title the owner gave and the conversations that work toward it (`goal_sessions`). Its progress is not stored: it is read, when
-- the strip is drawn, as the share of the steps of those conversations' accepted plans that are done, so it moves when a step does and there
-- is no counter to drift. A goal is open until the owner marks it done or drops it.
--
-- An idea is one suggestion the ideas job filed. It links to a place inside the app (`href`) and never acts: it holds no tool, no
-- arguments and no grant, and the only thing a tap on it does is go there. The owner can dismiss it. The job writes ideas only when the
-- proactivity dial allows them.
--
-- Removing a conversation removes its link to a goal, and removing a goal removes its links.

CREATE TABLE IF NOT EXISTS goals (
  id         TEXT PRIMARY KEY,                 -- uuid hex
  title      TEXT NOT NULL CHECK (length(trim(title)) > 0),
  created_ms INTEGER NOT NULL,
  updated_ms INTEGER NOT NULL,
  done_ms    INTEGER,                          -- the owner marked it done
  dropped_ms INTEGER,                          -- the owner dropped it
  CHECK (done_ms IS NULL OR dropped_ms IS NULL)
);

CREATE TABLE IF NOT EXISTS goal_sessions (
  goal_id    TEXT NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  linked_ms  INTEGER NOT NULL,
  PRIMARY KEY (goal_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_goal_sessions_session ON goal_sessions (session_id);

CREATE TABLE IF NOT EXISTS ideas (
  id           TEXT PRIMARY KEY,               -- uuid hex
  title        TEXT NOT NULL CHECK (length(trim(title)) > 0),
  why          TEXT NOT NULL DEFAULT '',
  href         TEXT NOT NULL CHECK (substr(href, 1, 1) = '/' AND substr(href, 1, 2) != '//'),   -- an address inside the app, never another site
  made_ms      INTEGER NOT NULL,
  dismissed_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_ideas_open ON ideas (made_ms) WHERE dismissed_ms IS NULL;
