-- What was the SERVER doing when the browser broke.
--
-- THE MEASUREMENT, AND DELIBERATELY NOT A RULE. A burst of `stream network error` rows
-- on `/app/brains` was recorded, and the obvious reading was
-- "the server restarted under an open tab". The obvious fix was a filter: ignore stream
-- errors in the first sixty seconds after a restart. That fix is REFUSED, and the reason is
-- the whole point of this migration — the burst came MINUTES after the restart, so
-- a sixty-second filter would have hidden nothing and taught us we had solved it.
--
-- The table could not answer the question either way, because it recorded what the browser
-- knew and nothing about the process it was talking to. Two columns, both facts the server
-- already holds at the moment the report arrives:
--
--   * `uptime_ms` — how long this process had been serving. "During a restart" becomes a
--     number instead of a theory, and the theory above is falsifiable rather than plausible.
--   * `build_hash` — WHICH BUILD the tab was talking to. A tab open across a promotion is
--     running one bundle against another build's server, which is a different failure from
--     a bug in either, and until now the two were indistinguishable in this table.
--
-- `user_agent` IS ALREADY HERE (025) and no column is added for the headless split: most
-- rows can carry a HeadlessChrome agent, so most of this table can be this project's
-- own driving of its own UI. Any reading of it excludes those first, and that is a query,
-- not a schema change.
--
-- Additive and nullable, so every row written before today keeps its meaning: NULL means
-- "recorded before the server said", never zero.

ALTER TABLE client_errors ADD COLUMN uptime_ms INTEGER;
ALTER TABLE client_errors ADD COLUMN build_hash TEXT;
