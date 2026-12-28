-- UNUSED: nothing reads or writes these two columns (the step hold was removed). They stay because migrations only add, so an older
-- release can still open a newer database (see 074).

ALTER TABLE runs ADD COLUMN hold_requested_ms INTEGER;
ALTER TABLE runs ADD COLUMN hold_requested_by TEXT;
