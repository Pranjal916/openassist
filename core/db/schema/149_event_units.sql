-- WHAT A MODEL CALL WEIGHS AGAINST THE RUN'S BUDGET, in units: tokens out + fresh input + a tenth of the cached read (`core.cost.metering.units_of`). A cached read is not spend, so a
-- long task no longer ends `budget_exceeded` after 25 calls for re-reading its own prompt. For a billed call it follows from `tokens_in`, `tokens_out` and `cache_read`; the column exists
-- so a resumed run sums what the first leg was charged, including the cached share an unbilled provider (Ollama reports none) was estimated to have read. NULL is a row written
-- before this and a row that is no model call: a sum reads it as `tokens_in + cache_read + tokens_out`.
ALTER TABLE events ADD COLUMN units INTEGER;
