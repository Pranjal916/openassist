-- The last result of each watch rule of an installed space (LLD-P3 §3.2): one row per (space, rule), overwritten by every run and holding no
-- history. `result` is the tool's answer as a JSON object (its `structuredContent`, else its text; `RoomSession.structured`), at most 64 KiB, and `read_at` is when it was read (epoch milliseconds); a run
-- that fails leaves the last good pair standing and sets `error`, a sentence of at most 2 KiB, so one failed read does not blank a block. A
-- run that succeeds clears `error`. `at` is when the latest run ended, success or not: it is what the next run is timed from. A row holds a
-- result, an error or both and never neither. A result is for display and no model reads it. Rows go with their space: the cascade removes
-- them, and a reinstall that replaces the space's manifest deletes them in `core.spaces.adapters.store`, since a rule it kept could mean
-- another tool by then.

CREATE TABLE IF NOT EXISTS space_watch_results (
  space   TEXT NOT NULL REFERENCES spaces(name) ON DELETE CASCADE,
  rule    TEXT NOT NULL,
  result  TEXT,
  read_at INTEGER,
  error   TEXT,
  at      INTEGER NOT NULL,
  PRIMARY KEY (space, rule),
  CHECK ((result IS NULL) = (read_at IS NULL)),
  CHECK (result IS NOT NULL OR error IS NOT NULL)
);
