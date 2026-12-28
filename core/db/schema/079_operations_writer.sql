-- Which service opened this row. A pid stopped being evidence of who owns an
-- operation when every service became pid 1 in a container of its own; NULL is a
-- process that claimed no role -- a CLI, a `compose exec`, or a row older than this.
ALTER TABLE operations ADD COLUMN writer TEXT;
