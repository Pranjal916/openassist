-- The levers the owner turns become DATA, so turning one is not a code change.
--
-- The requirement: an owner who hits the per-run token cap a few turns into a conversation
-- must be able to see and change the budget in a settings area of the UI, rather than raise
-- a cap in the code. Levers belong to configuration the UI edits, not to constants in the
-- source that only someone changing code can move.
--
-- WHY A TABLE AND NOT ANOTHER config/*.json. The four config files in this repo are
-- BUILD-TIME artifacts: they are committed, reviewed in a diff, and read identically by
-- the Go gateway and by Python (`config/policy.json` is the load-bearing example, and the
-- reason a second copy in Python would be a defect). A lever the owner turns at 10pm from
-- a phone is a RUN-TIME artifact. Writing it into a committed file would mean the running
-- product edits its own source checkout -- which a pinned deployment makes a lie the
-- moment it is upgraded over -- and would put an owner preference into the same review
-- surface as a security rule. Different lifecycle, different store. `config/policy.json`
-- deliberately does NOT move here: a rail is not a preference.
--
-- SCOPE IS PART OF THE IDENTITY, not a column somebody remembers to filter on. A row is
-- keyed `(scope, scope_id, key)`, where scope is 'global' or 'conversation'. That shape is
-- what lets "raise the budget for THIS conversation" exist without either a second table
-- or a global change the owner did not ask for -- the distinction
-- between wanting more spend on one question and wanting it forever.
--
-- NO DEFAULTS LIVE HERE. The registry in `core/settings.py` owns every default, bound, and
-- label; this table holds only DEPARTURES from it. A settings store that also holds
-- defaults has two sources of truth for the same number the first time a default changes,
-- and the one in the database always wins by accident. Absent row = the declared default,
-- which also means the table starts empty and a fresh install needs no seeding.

CREATE TABLE IF NOT EXISTS settings (
  scope      TEXT    NOT NULL,            -- 'global' | 'conversation'
  scope_id   TEXT    NOT NULL DEFAULT '', -- '' for global; the session id otherwise
  key        TEXT    NOT NULL,            -- must exist in core.settings.REGISTRY
  json       TEXT    NOT NULL,            -- the value, JSON-encoded, validated on write
  -- WHO moved it and WHY, because a lever with no provenance is indistinguishable from a
  -- bug six weeks later. `source` is 'owner' | 'offer' | 'cli' | 'job': the 'offer' value
  -- is the one-tap raise the chat surface presents when a turn dies at its cap, and it is
  -- worth telling apart from a deliberate visit to a settings screen -- one is the owner
  -- choosing a policy, the other is the owner clearing an obstacle.
  source     TEXT    NOT NULL DEFAULT 'owner',
  updated_ms INTEGER NOT NULL,
  PRIMARY KEY (scope, scope_id, key)
);

-- Reading every override for one conversation happens on every turn of that conversation,
-- so it is the one access path that must not be a scan.
CREATE INDEX IF NOT EXISTS idx_settings_scope ON settings(scope, scope_id);
