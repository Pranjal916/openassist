-- The feedback loop, and a todo that can be told no.
--
-- `feedback` is a note the owner types where the trouble happened, carrying the context
-- needed to reproduce it (route, build, whatever ids were on screen). The server is
-- already the recorder, so the envelope is three ids and the words, never a session
-- replay.
--
-- `state` is new | kept: `kept` means it has been read and acted on.
CREATE TABLE IF NOT EXISTS feedback (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          INTEGER NOT NULL,
  text        TEXT    NOT NULL,
  -- Where the user was: the app route, verbatim.
  route       TEXT    NOT NULL DEFAULT '',
  -- Which build the user was looking at, so "the button is wrong" ages honestly.
  build       TEXT    NOT NULL DEFAULT '',
  -- The ids that were on screen, when the route carries them. Nullable, never guessed.
  session_id  TEXT,
  trace_id    TEXT,
  state       TEXT    NOT NULL DEFAULT 'new',
  kept_ms     INTEGER
);

-- A suggested todo that was declined. Distinct from done (it happened) and from deletion
-- (it never existed): a rejection is data — the reject-rate is how the suggester
-- learns it is suggesting badly, which is the point: a way to see whether these todos
-- are useful, and slowly learn.
ALTER TABLE todos ADD COLUMN rejected_ms INTEGER;
