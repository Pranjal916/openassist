-- A near-duplicate is a DEDUPE CANDIDATE, not a link. This is where it waits.
--
-- The graph-expansion bar refused promotion at question time and named the reason in its own
-- gate record: the derived edges included restatements -- two notes that say the same thing
-- -- and an edge between them adds a second copy of a passage the retriever already had.
-- The named next step was an edge QUALITY bar, and a quality bar that merely drops the pair
-- throws away the most actionable fact the graph produces about a brain. So the pair is not
-- dropped, it is filed here, and the curator is its consumer.
--
-- WHY A TABLE AND NOT A `kind` IN note_links. Every row in `note_links` is drawn. A
-- restatement is the opposite of something to draw -- the whole finding is "these two nodes
-- should be ONE node" -- and a renderer that has to know which kinds are real edges and
-- which are anti-edges is a renderer that will eventually draw one. Different object,
-- different lifetime, different table: an edge is derived data rewritten on every pass,
-- while a human's verdict on a duplicate has to survive that pass.
--
-- STATUS IS THE PART THAT SURVIVES RE-DERIVATION. The derivation job rewrites `open` rows
-- freely -- they are just this pass's opinion. It must never rewrite a row a human or the
-- curator has already ruled on: `dismissed` means "these differ in a way the vectors cannot
-- see, stop asking", and re-proposing a dismissed pair every night is how a queue becomes
-- something nobody opens.
--
-- THRESHOLD, MEASURED FIRST (a folder of several hundred embedded notes). Each
-- note's nearest same-brain neighbour: p5 0.335, p50 0.527, p95 0.672. The bottom of that
-- distribution is BIMODAL and the gap is the argument: four notes sit at distance 0.000
-- (exact duplicates, such as a capture saved twice), and then there is
-- NOTHING until 0.170 -- which is the same email thread on two different days, a genuine
-- link rather than a duplicate. `links.RESTATEMENT_DISTANCE = 0.15` is placed in that empty
-- band, so it is a constant read off a gap in the data rather than a number chosen for how
-- much it filters. If pairs start appearing between 0.05 and 0.15, that is evidence about
-- the corpus worth having, not a knob to retune.

CREATE TABLE IF NOT EXISTS note_duplicates (
  id       INTEGER PRIMARY KEY,
  -- Lower id first, always -- the same unordered-pair convention `tag_edges` and
  -- `semantic_edges` write their rows with. Without it the same duplicate is two rows and
  -- the queue double-counts the brain's untidiness.
  a_id     INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  b_id     INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  -- Denormalised so "which of these cross a brain boundary" is a predicate rather than two
  -- joins. The cross-brain pass and the within-brain pass replace their own rows and must
  -- not replace each other's.
  ns_a     TEXT    NOT NULL,
  ns_b     TEXT    NOT NULL,
  distance REAL    NOT NULL,            -- vector distance; LOWER IS CLOSER, as everywhere
  found_ts INTEGER NOT NULL,
  -- 'open'      -- this pass's finding, rewritten freely by the next one
  -- 'dismissed' -- ruled not a duplicate; never re-proposed
  -- 'merged'    -- acted on; kept as the audit trail of a note that no longer exists alone
  status   TEXT    NOT NULL DEFAULT 'open',
  UNIQUE (a_id, b_id)
);

-- The queue's read path: "what is open, closest first".
CREATE INDEX IF NOT EXISTS idx_note_duplicates_status ON note_duplicates(status, distance);
