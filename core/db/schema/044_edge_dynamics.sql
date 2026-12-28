-- Which links are ALIVE -- a sidecar, deliberately not columns on `note_links`.
--
-- WHY A SEPARATE TABLE IS THE WHOLE DESIGN, and it is a scar rather than a preference.
-- `core/jobs/graph.py::rederive` runs nightly and REPLACES every edge wholesale: it exists
-- because this project already learned that fixing an extractor does not repair the rows it already wrote, so
-- any derived table has to be a cache of a function that can change underneath it. Usage
-- history is the opposite kind of fact. It is not derivable from the notes at all -- it is a
-- record of what the owner actually asked for, and re-deriving the graph must not erase it.
-- Columns on `note_links` would be destroyed every night by the job that keeps that table
-- honest.
--
-- KEYED ON THE EDGE, NOT ON ITS ROW ID, for the same reason: `note_links.id` is
-- AUTOINCREMENT and a nightly rebuild issues new ones, so a foreign key to it would dangle by
-- morning. (src_id, target_id, kind) survives the rebuild because it describes the same two
-- notes and the same relationship.
--
-- NO DECAY WRITER, AND THIS IS THE SECOND HALF OF THE SAME ARGUMENT. Strength fades with time
-- since last use (Ebbinghaus), and the obvious implementation is a nightly pass that
-- multiplies every row down. That would be a job whose only output is a number nobody
-- verified, running against the clock, on rows another job is replacing -- and a bug in it
-- would be invisible because the numbers would still look plausible. So decay is computed AT
-- READ TIME from `last_activated_ms` and `stability` (`core/memory/dynamics.py::decayed`).
-- What is stored is only what actually happened: how many times, and when last. Every
-- displayed strength is a pure function of those two facts and the current clock, which means
-- it cannot drift, cannot need repair, and cannot be wrong in a way a test would not catch.
--
-- WHAT THIS MAY NOT DO. It may not reach ranking. A pre-registered bar for graph
-- expansion improving retrieval, the bar was not met, and expansion stays OFF -- publishing
-- the gate that refused is why that number is trustworthy. Usage-weighted edges are a more
-- tempting version of the same idea and they get the same treatment: `tests/test_dynamics.py`
-- asserts no ranking path reads this table, and that pin is mutation-proved. This drives what
-- the GRAPH SCREEN draws, which is a question about what the owner can see, not about what
-- the retriever believes.

CREATE TABLE IF NOT EXISTS edge_dynamics (
  id             INTEGER PRIMARY KEY,
  src_id         INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  target_id      INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  -- Which relationship between those two notes this describes. An edge can be both a
  -- `cooccur` and a `semantic` one, and they are different facts with different histories.
  kind           TEXT    NOT NULL,
  -- Hebbian weight. Grows by POTENTIATION_INCREMENT per co-access, capped at MAX_STRENGTH.
  -- This is the UNDECAYED value; the reader applies decay.
  strength       REAL    NOT NULL DEFAULT 1.0,
  -- Decay resistance. Grows only on SPACED reinforcement (Cepeda), so a burst of ten
  -- questions in one minute makes an edge strong and not yet durable, which is the correct
  -- reading of what that burst is evidence for.
  stability      REAL    NOT NULL DEFAULT 1.0,
  -- When this edge was last used to answer something. The clock the decay reads.
  last_activated_ms INTEGER NOT NULL,
  -- How many times, cumulatively. Never decayed -- a count of things that happened is not a
  -- thing that fades, and keeping it separate from `strength` is what lets the screen say
  -- "answered together 11 times" beside a line that is currently thin.
  access_count   INTEGER NOT NULL DEFAULT 0,
  first_seen_ms  INTEGER NOT NULL,
  UNIQUE (src_id, target_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_edge_dynamics_pair ON edge_dynamics(src_id, target_id);
