-- Reprice every Sonnet 5 row to the published market rate. The number we stored
-- is the CLI's own `costUSD`, and the CLI prices Sonnet 5 at a rate that was cancelled.
--
-- WHAT WAS MEASURED, because the first explanation of this was wrong and the second one
-- had to come from a real run rather than from arithmetic that merely looked conclusive.
-- A run's reported `costUSD` matches its token counts at 3.00/15.00/0.30/6.00 and not at
-- 2.00/10.00/0.20/4.00.
--
-- So the vendor's own cost figure still uses $3/$15, the increase that
-- platform.claude.com now states in as many words "will not occur":
--
--     "The $2/$10 per million input/output token pricing for Claude Sonnet 5, announced
--      at launch as introductory pricing through August 31, 2026, is now the standard
--      price. The previously scheduled increase to $3/$15 per million input/output
--      tokens on September 1, 2026 will not occur."
--
-- Every other model checks out against both sources: opus-5 and
-- haiku-4-5 rows reconcile exactly to the published book. Only Sonnet 5 diverges,
-- and our own price book had drifted to the same cancelled rate independently -- which is
-- why the reconciliation test could not see it. It compares the book against `costUSD`,
-- and here the two agree while both are stale.
--
-- WHY WE OVERRIDE THE VENDOR'S NUMBER, which is not a step to take lightly.
-- `core/cost/metering.py` treats `costUSD` as authoritative on the deliberate reasoning
-- that a collected number beats an estimated one. That reasoning holds whenever the two
-- disagree by accident. It does not hold here, because `baseline_cost` is defined as what
-- the work WOULD cost at market, and the market price of Sonnet 5 is $2/$10 today -- it is
-- what the owner would be billed if they moved to the API tomorrow, which is the entire
-- question the efficiency ledger exists to answer. Keeping the vendor's figure would mean
-- publishing a multiplier inflated by an obsolete price, and the error runs in the
-- direction that flatters us. When a self-serving number and a published one disagree,
-- the published one wins and the divergence gets written down rather than absorbed.
--
-- IT IS SAFE TO RECOMPUTE, and this was checked rather than assumed. Every Sonnet 5
-- row reproduces to the last floating-point bit from their own token
-- counts at 3.00/15.00/0.30/6.00 with the 1-hour cache-write rate. Nothing else is mixed
-- into the column, no row used the 5-minute rate, and the arithmetic below inverts it
-- exactly. (The `cache_write` column does not carry its TTL -- one column, two rates,
-- 1.25x and 2.0x. Storing it is a planned follow-up; until then this migration is sound only under the
-- 1-hour assumption every existing row satisfies.)
--
-- IDEMPOTENT ON PURPOSE: the arithmetic is the published book applied to token counts, so
-- a correct row is rewritten to itself. Every database has its own migration history,
-- so it runs once per database, on different data.
--
-- Every efficiency multiplier published before this migration was overstated.
--
-- The recurrence guard is NOT this file. It is a separate change: store the vendor's
-- figure beside the book's on every run, and fail when they diverge without a named,
-- dated entry saying why. This divergence is the register's first entry.

CREATE TABLE IF NOT EXISTS cost_corrections (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  applied_ms  INTEGER NOT NULL,
  model       TEXT    NOT NULL,
  reason      TEXT    NOT NULL,
  rows_seen   INTEGER NOT NULL,
  before_usd  REAL    NOT NULL,
  after_usd   REAL    NOT NULL
);

-- Written BEFORE the update. Once the UPDATE lands, the old value exists nowhere else and
-- the correction is unreconstructible; a re-run would then read as a no-op with no trace.
INSERT INTO cost_corrections (applied_ms, model, reason, rows_seen, before_usd, after_usd)
SELECT
  CAST(strftime('%s','now') AS INTEGER) * 1000,
  'claude-sonnet-5',
  'CLI costUSD prices Sonnet 5 at the cancelled 3.00/15.00/0.30/6.00; published market '
  || 'rate is 2.00/10.00/0.20/4.00. Recomputed at cache_write_1h, the rate every existing row '
  || 'matches.',
  COUNT(*),
  COALESCE(SUM(baseline_cost), 0.0),
  COALESCE(SUM((tokens_in * 2.00 + tokens_out * 10.00
                + cache_read * 0.20 + cache_write * 4.00) / 1000000.0), 0.0)
FROM events
WHERE kind = 'model_call' AND provider = 'anthropic' AND model LIKE 'claude-sonnet-5%';

UPDATE events
   SET baseline_cost = (tokens_in * 2.00 + tokens_out * 10.00
                        + cache_read * 0.20 + cache_write * 4.00) / 1000000.0
 WHERE kind = 'model_call' AND provider = 'anthropic' AND model LIKE 'claude-sonnet-5%';
