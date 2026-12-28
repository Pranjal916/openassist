-- A call the door refused is a row too: `kind` gains `refused`, beside `held` (a loop write waiting
-- for the owner) and the four words 115 checks. `tool` always names the real tool that was held or
-- refused (`memory_write`, `memory_edit_head`, ...), never a name made from `kind`.
--
-- A rebuild, since SQLite cannot change a CHECK in place. Columns, order and rows are kept exactly
-- (115 + 116).
CREATE TABLE memory_access_by_kind (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        INTEGER NOT NULL,
  run       TEXT    NOT NULL,
  turn      TEXT    NOT NULL DEFAULT '',
  kind      TEXT    NOT NULL CHECK (kind IN ('digest', 'read', 'search', 'write', 'held', 'refused')),
  namespace TEXT    NOT NULL DEFAULT '',
  path      TEXT    NOT NULL DEFAULT '',
  line      INTEGER NOT NULL DEFAULT 0,
  text_hash TEXT    NOT NULL DEFAULT '',
  claim_id  TEXT    NOT NULL DEFAULT '',
  bytes     INTEGER NOT NULL DEFAULT 0,
  posture   TEXT    NOT NULL DEFAULT '',
  tool      TEXT    NOT NULL DEFAULT '',
  paths     TEXT    NOT NULL DEFAULT ''
);

INSERT INTO memory_access_by_kind
  (id, ts, run, turn, kind, namespace, path, line, text_hash, claim_id, bytes, posture, tool, paths)
SELECT id, ts, run, turn, kind, namespace, path, line, text_hash, claim_id, bytes, posture, tool, paths
FROM memory_access;

DROP TABLE memory_access;
ALTER TABLE memory_access_by_kind RENAME TO memory_access;

CREATE INDEX IF NOT EXISTS idx_memory_access_ts ON memory_access(ts);
