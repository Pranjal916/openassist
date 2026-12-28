-- The model one conversation answers with, as the picker names it (`<slug>/<model>`).
--
-- NULL is Auto: the turn runs on `models.chain`, which is how every row written before this
-- migration has always run. A value is the owner's pick for this conversation alone
-- (`PATCH /sessions/{id}`), and a turn that names no model of its own runs on it.
ALTER TABLE sessions ADD COLUMN model TEXT;
