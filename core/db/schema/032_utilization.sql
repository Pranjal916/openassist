-- Store the vendor's own utilization fraction, if it ever arrives.
--
-- The gauge says "OpenAssist's share of this window" and means it: it sums
-- OUR baseline_cost inside the window bounds, which cannot see the user's other
-- sessions and therefore always reads lower than the percentage in their TUI. That honesty is
-- correct and it is also the gauge's credibility problem -- the owner trusts the number they can
-- check, and ours competes with it while measuring something else.
--
-- The percentage exists. An established fact --
-- the `rate_limit_event` payload is {status, resetsAt, rateLimitType, overageStatus, ...}
-- with no fraction anywhere -- and that is a correct description of what WE receive, not of
-- what the CLI knows. Anthropic returns `anthropic-ratelimit-unified-{5h,7d}-utilization`
-- response headers; the binary parses them into a per-window map and renders
-- `used_percentage` on the status line, and the Agent SDK models `utilization: float | None`
-- ("Fraction of the rate limit consumed, 0.0 to 1.0") as an optional member of the very
-- object we already parse.
--
-- So this column is a CATCHER, not a feature. `claude_runner` already stores the whole
-- `rate_limit_info` dict; if a future CLI puts `utilization` on it, the number lands here
-- with no further change. Our single captured fixture does not have it, which is one sample
-- and not proof of absence. Two columns and no behaviour is the right size of bet: nothing
-- computes from this yet, and the gauge keeps saying "OpenAssist's share" until a real value
-- shows up in `utilization_seen_ms`.
--
-- NULL means "the vendor did not tell us", and that is deliberately distinguishable from
-- 0.0, which would mean "the window is empty". A gauge that cannot tell those apart is the
-- defect class this project counts.

ALTER TABLE rate_limit_windows ADD COLUMN utilization        REAL;
ALTER TABLE rate_limit_windows ADD COLUMN utilization_seen_ms INTEGER;
