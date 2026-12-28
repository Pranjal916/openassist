-- The reason typed into a deny, recorded where the decision itself lives.
--
-- "Ignore" on a card is spelled deny + reason — a bulk decide's checkbox UI has no third
-- state, and a deny with no explanation on an irreversible action's history reads like the
-- silent third state that rule exists to prevent. The reason was already being appended to
-- the RUN's own `output` column (`core.audit.close_denied_run`), which is durable but not
-- queryable: an approval with no run row at all (there is one shape that has none — a
-- decision filed before any run existed) had nowhere for it to land, and the history/decided
-- reads had no field to return it on even when a run row did exist.
--
-- NULLABLE, DELIBERATELY, WITH NO BACKFILL. Every row decided before this column existed
-- recorded its reason (if any) only in the run's `output`, which this migration does not
-- walk and re-parse — a reason recoverable only from a run row that may not exist is not a
-- fact this migration can assert without inventing one. NULL means "decided before this
-- column existed, or decided with no reason given"; both are honest states a reader can
-- tell apart from "the run's own output" only by knowing this column did not exist yet,
-- which is exactly what a migration with no backfill already says.

ALTER TABLE approvals ADD COLUMN decided_reason TEXT;
