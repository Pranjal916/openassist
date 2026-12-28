-- Where a conversation's facts were last extracted (E9.13).
--
-- `flushed_ms` is the `created_ms` of the newest message the idle-or-closed extraction
-- (`core.jobs.flush`) has already read from this conversation, NULL if it has read none. The
-- next flush reads only what is newer, so a conversation that goes quiet, is resumed and goes
-- quiet again is read twice but never read twice over. The nightly extraction does not use it.
ALTER TABLE sessions ADD COLUMN flushed_ms INTEGER;
