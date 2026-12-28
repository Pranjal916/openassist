-- What the scheduled chain check last found, as one row the health endpoint reads.
--
-- ONE ROW, REPLACED, for the reason `scheduler_pulse` (028) is: the history of every check
-- is a run row under the job `verify-chain`, and a growing copy here would be a second,
-- worse record. `core/jobs/chain.py` is the only writer and the only reader. The primary key
-- is pinned to 1 so there is one answer to "when was the chain last checked".
--
-- `breaks` is a JSON array of the names `audit.verify_chain` returned; `alert` is `sent`,
-- `unset` or `failed: <why>`. No row at all means the job has never run, which the health
-- field says as null rather than as an empty check.

CREATE TABLE IF NOT EXISTS verify_chain_state (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  checked_ms INTEGER NOT NULL,
  breaks     TEXT    NOT NULL DEFAULT '[]',
  alert      TEXT    NOT NULL
);
