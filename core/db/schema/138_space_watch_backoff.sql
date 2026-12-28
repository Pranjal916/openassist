-- HOW MANY READS IN A ROW HAVE FAILED, per watch rule. A failing rule used to come due again on its own clock however many times it had failed (a rule that is read every
-- five minutes was tried 12 times an hour against a plugin that had been refused its token for a day), and each try starts a room. The runner now waits longer after each
-- failure (`core.spaces.app.watch.wait_s`) and a success resets the count to 0. A row written before this holds 0, which is the rule's own clock.
ALTER TABLE space_watch_results ADD COLUMN fails INTEGER NOT NULL DEFAULT 0;
