-- Ask, Plan and Act: how much a conversation's turns may do before they ask.
--
-- `sessions.mode` is the conversation's current mode, set when it is made and moved by a turn
-- or a patch that names one. `act` is today's behaviour, so every row written before this
-- migration, and every turn that names no mode, keeps running exactly as it did.
--
-- `runs.mode` is the mode THIS run was admitted under, and `runs.plan_approved` says whether the
-- owner has approved its plan. They sit on the run, not only on the session, because the loop
-- and the gateway of a resumed leg read the run (`core.loop.mode`), and because the owner may
-- change the conversation's mode while a run waits on a card. A mode only narrows: nothing here
-- lets a call through that policy would pause or refuse.
ALTER TABLE sessions ADD COLUMN mode TEXT NOT NULL DEFAULT 'act'
  CHECK (mode IN ('ask', 'plan', 'act'));
ALTER TABLE runs ADD COLUMN mode TEXT NOT NULL DEFAULT 'act'
  CHECK (mode IN ('ask', 'plan', 'act'));
ALTER TABLE runs ADD COLUMN plan_approved INTEGER NOT NULL DEFAULT 0;
