-- One row per call through the memory door: what the loop was handed from memory or asked of it, by
-- which run, under which posture (`core.memory.adapters.access`). A row never keeps the text.
--
-- `turn` names the call within the run: the model's tool-call id, empty for the digest. `kind` is
-- digest, read, search, write or held. `namespace`, `path` and `line` name what a call touched and
-- stay empty where it touched many (a digest, a search). `text_hash` is the first 16 hex of the
-- sha256 of the text that crossed (the claim for a write, the reply for the rest). `claim_id` is
-- set for a write. `posture` is the sentinel's word for the session, '' when it gave none.
--
-- 90 days are kept, swept by the nightly curation (`core.jobs.builtin`); `idx_memory_access_ts` is
-- that sweep's index. `runs.memory_used` stays beside this table, not replaced by it.
CREATE TABLE IF NOT EXISTS memory_access (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        INTEGER NOT NULL,
  run       TEXT    NOT NULL,
  turn      TEXT    NOT NULL DEFAULT '',
  kind      TEXT    NOT NULL CHECK (kind IN ('digest', 'read', 'search', 'write', 'held')),
  namespace TEXT    NOT NULL DEFAULT '',
  path      TEXT    NOT NULL DEFAULT '',
  line      INTEGER NOT NULL DEFAULT 0,
  text_hash TEXT    NOT NULL DEFAULT '',
  claim_id  TEXT    NOT NULL DEFAULT '',
  bytes     INTEGER NOT NULL DEFAULT 0,
  posture   TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_memory_access_ts ON memory_access(ts);
