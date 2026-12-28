-- A finding that survives the night, and a feedback row that says who filed it.
--
-- `core/triage.py` has detected things for a while and reported them to a terminal. Nothing
-- remembered. So a problem present on four consecutive nights read as four separate
-- discoveries, and a problem that stopped happening was indistinguishable from one nobody
-- ran the detector for. Neither of those is a fact anybody can act on, and both defeat
-- the point of having a detector at all: the product is supposed to catch these so that
-- nobody has to type up the same broken screen every time it breaks.
--
-- The dedupe key is a FINGERPRINT of the problem, not of the report: headlines carry
-- counts ("the server restarted 392 times"), and a key that includes the count makes every
-- night a new problem. `core/findings.py::fingerprint` normalises digits and hex ids out.
--
-- INSTANCE IS PART OF THE IDENTITY, deliberately. The same fault on two instances is two
-- rows, because they are two facts about two machines, and conflating them is what happens
-- when one indicator reports another instance's business as its own.
CREATE TABLE IF NOT EXISTS findings (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  fingerprint  TEXT    NOT NULL,
  detector     TEXT    NOT NULL,
  instance     TEXT    NOT NULL DEFAULT '',
  severity     TEXT    NOT NULL DEFAULT '',
  -- The most recent wording, so the row reads like the sweep that last saw it. The
  -- fingerprint is what makes it the same row; the headline is free to say "401" today
  -- where it said "392" yesterday.
  headline     TEXT    NOT NULL,
  detail       TEXT    NOT NULL DEFAULT '',
  evidence     TEXT    NOT NULL DEFAULT '[]',
  next         TEXT    NOT NULL DEFAULT '',
  first_seen   INTEGER NOT NULL,
  last_seen    INTEGER NOT NULL,
  -- How many sweeps have seen it. Two nights of the same fault is `sweeps = 2`, which is
  -- the number that tells a reader this is a standing problem rather than a blip.
  sweeps       INTEGER NOT NULL DEFAULT 1,
  -- The worst the detector's own count ever got. Kept beside the latest so a fault that is
  -- receding can be told from one that is not.
  peak         INTEGER NOT NULL DEFAULT 0,
  latest       INTEGER NOT NULL DEFAULT 0,
  -- open | muted | closed. Closing is a HUMAN act, never inferred from absence: a detector
  -- that did not run is not evidence that the fault went away, and a table that closes rows
  -- on silence would report a broken detector as good news.
  state        TEXT    NOT NULL DEFAULT 'open',
  closed_ms    INTEGER,
  note         TEXT    NOT NULL DEFAULT '',
  UNIQUE (fingerprint, instance)
);

CREATE INDEX IF NOT EXISTS idx_findings_state ON findings (state, last_seen DESC);

-- WHO FILED IT. The feedback table holds what the owner typed, and this migration gives
-- the machine a way to file too — so the column exists to keep them apart. `owner` for the
-- rows a person typed, a detector's own name for the rest.
--
-- The default backfills every existing row as `owner`, which is not a convenience but the
-- truth: every feedback row that exists today was typed by the owner.
ALTER TABLE feedback ADD COLUMN source TEXT NOT NULL DEFAULT 'owner';
