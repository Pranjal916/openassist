-- Who queued a job, signed. A queued job_runs row is a request the clock's sweep runs, and the agent can write this table: one INSERT of a
-- queued row with tapped = 1 ran a job that asks first, and one of any kind ran a job the owner had switched off, with no card and no owner act.
-- The console signs every row it queues (core/security/decision_mac.queued_tag: the job, its time and the tapped bit) with the key the agent
-- never holds, and the sweep runs a queued row only if the signature is the one its own fields imply. A row with no signature is not run.
ALTER TABLE job_runs ADD COLUMN tapped_mac TEXT;
