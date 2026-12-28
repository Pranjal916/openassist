-- 012_operations.sql: make invisible work impossible.
--
-- This migration exists because of a specific product failure, and the schema is shaped
-- by it rather than by a feature list. A user could accept an onboarding proposal in the
-- UI and reasonably conclude that onboarding was done. It was not:
-- accepting a namespace map is a DECISION, and applying it is a separate ACT that only
-- `openassist onboard --ingest` performed. Nothing anywhere said so. Chat turns then ran
-- against a brain holding zero notes, and answered accordingly.
--
-- The bug was not in `proposals.accept()` — the decide/apply split is deliberate and
-- correct (see core/proposals.py). The bug was that the split was invisible. An accepted
-- proposal and an applied one were the same row in the same state, so no surface could
-- have told them apart even if one had tried.
--
-- Three columns and one table, each answering one half of "what is happening right now?":
--
-- `proposals.applied_ms`  When the decision actually took effect — NULL for a decision
--                         that has been made but not carried out. This is the column that
--                         makes `accepted but never applied` a queryable state instead of
--                         an inference nobody drew. `activity.py` reads exactly this to
--                         raise the `unapplied` item, and the ingest sets it.
-- `proposals.next_step`   The concrete act a human must take next, written by whoever
--                         raised the proposal — the one party who knows. Storing it beats
--                         deriving it in the UI: the UI would need a case per proposal
--                         kind, and the kind that got missed would be the new one.
--
-- `operations`            Long-running work, as a STATUS TABLE updated in place — not an
--                         event log. This distinction is load-bearing. `events` is
--                         append-only and immutable because it is the ledger; a progress
--                         bar that appended a row per tick would put thousands of rows of
--                         UI chrome into the table the efficiency multiplier is computed
--                         from. So progress rewrites one row, and the ledger stays clean.
--                         `trace_id` is the join back to the ledger when an operation ran
--                         a task; it is NULL for pure-local work like an ingest.
--
-- `note_links`            Edges between notes. 011 explicitly declined to add this table,
--                         on the correct grounds that nothing produced edges yet and an
--                         always-empty table is worse than none. That changes here: a later
--                         graph view and a later ingest v2 extract `[[wikilinks]]` at write
--                         time, so the producer lands in the same program as the consumer.
--                         `target_path` is TEXT rather than a note id on purpose — a
--                         wikilink can point at a note that does not exist yet, and
--                         dropping those edges would silently hide exactly the broken
--                         links a brain audit should surface.
--
-- events stays at exactly 20 columns. Nothing here touches it.

CREATE TABLE IF NOT EXISTS operations (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT    NOT NULL,           -- ingest | release | reindex | eval | bench | …
  label      TEXT    NOT NULL,           -- human sentence, shown as-is
  started_ms INTEGER NOT NULL,
  ended_ms   INTEGER,                    -- NULL means still running; see the partial index
  status     TEXT    NOT NULL DEFAULT 'running',   -- running | ok | failed | refused
  pid        INTEGER,                    -- the process that owns it; a stale row is one
                                         -- whose pid is gone, which is checkable
  host_env   TEXT,                       -- the instance name — which instance is doing this
  phase      TEXT,                       -- current phase name
  message    TEXT,                       -- current line, e.g. "work +187 added"
  done       INTEGER NOT NULL DEFAULT 0,
  total      INTEGER,                    -- NULL when the total is not knowable in advance
  updated_ms INTEGER NOT NULL,
  trace_id   TEXT,                       -- join to runs/events when this operation ran a task
  detail     TEXT                        -- JSON: the final report, or the refusal reason
);

-- The dashboard's hot query is "is anything running?", asked twice a second by the live
-- watcher. A partial index makes it read only the open rows, so the cost does not grow
-- with the history of every ingest ever performed.
CREATE INDEX IF NOT EXISTS idx_operations_open ON operations(started_ms DESC)
  WHERE ended_ms IS NULL;
CREATE INDEX IF NOT EXISTS idx_operations_recent ON operations(started_ms DESC);

ALTER TABLE proposals ADD COLUMN applied_ms INTEGER;

ALTER TABLE proposals ADD COLUMN next_step TEXT;

-- `payload`                The machine-readable parameters of the act, as JSON, written
--                          by whoever raised the proposal. Its absence is what made the
--                          UI apply button impossible to build correctly: a namespace-map
--                          proposal is *about* a specific vault root, and that root
--                          existed only inside the rendered markdown a human reads. The
--                          apply path would have had to parse the consent manifest to
--                          find out what it was applying — a parser over a document whose
--                          format exists for human eyes, deciding which of the owner's
--                          directories to read. The body stays the thing you READ; this
--                          is the thing the machine ACTS on, and the fingerprint check
--                          still stands between it and any write.
ALTER TABLE proposals ADD COLUMN payload TEXT;

CREATE TABLE IF NOT EXISTS note_links (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  src_id      INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  target_path TEXT    NOT NULL,          -- as written in the link, unresolved
  target_id   INTEGER REFERENCES notes(id) ON DELETE SET NULL,  -- resolved, or NULL = broken
  kind        TEXT    NOT NULL DEFAULT 'wikilink'               -- wikilink | tag | backlink
);

CREATE INDEX IF NOT EXISTS idx_note_links_src ON note_links(src_id);
CREATE INDEX IF NOT EXISTS idx_note_links_target ON note_links(target_id);

-- The same partial-index argument as operations: "which runs are live" is polled by the
-- watcher, and a full index scan over every run ever made would grow without bound.
CREATE INDEX IF NOT EXISTS idx_runs_running ON runs(started_ts DESC)
  WHERE status = 'running';
