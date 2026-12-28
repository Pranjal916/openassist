-- Which of the two decide paths recorded this row: 'single' (one card, one tap) or 'bulk'
-- (the collection endpoint, POST /api/v1/approvals/decide). The fatigue telemetry
-- (`core.audit.telemetry_classes`) needs to tell them apart: ten rows a bulk decide closes
-- on one clock tick would fold into the per-class TAP-TIME median as ten near-instant taps,
-- reporting a fatigue class as suddenly collapsing to zero when nobody actually tapped any
-- faster — they tapped once. Approve rate still counts every row, bulk included, because a
-- bulk approval genuinely is an approval; only the tap-time median excludes it.
--
-- NULLABLE, DELIBERATELY, WITH NO BACKFILL. Every row written before this migration decided
-- through the one path that existed, and stamping them all 'single' after the fact would
-- assert a fact the row never recorded — `decide()` wrote no via marker at all before
-- today. NULL means "decided before this column existed", a fact distinct from either
-- enum value, and `telemetry_classes` treats it the same as 'single' for the tap-time
-- median (the honest read of "we don't know" is "assume one tap", not "assume bulk and
-- throw the row's timing away") without ever writing a value nobody actually observed.
--
-- `core.audit.decide()` stamps every NEW decision going forward — 'single' by default,
-- 'bulk' from the one caller that decides more than one id per call.

ALTER TABLE approvals ADD COLUMN decided_via TEXT;
