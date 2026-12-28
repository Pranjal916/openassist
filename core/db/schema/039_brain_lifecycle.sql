-- Brains become data, so what happened to one becomes a row.
--
-- The rule is that every namespace may cross-talk, cross-write and cross-update with the
-- others, and that brains a user can make themselves are audit-logged and understood by the
-- system: a created brain is announced, and the user can rework it. That is an ANNOUNCE-AND-REWORK loop, not an approval
-- queue, and this table is what makes both halves possible: it is how a creation is
-- announced with evidence, and how a rework knows what it is undoing.
--
-- APPEND-ONLY, ONE ROW PER VERB, NEVER UPDATED. A brain's history is exactly the sequence
-- of things done to it. Mutating a `state` column in place would answer "what is it now"
-- and destroy "how did it get there", and the second question is the one you have at 2am
-- when a namespace nobody remembers creating is denying tool calls.
--
-- WHY `policy_sha256_before/after` AND `reload_ok` ARE THE POINT. Creation is a handshake
-- across two processes that read the same file on DIFFERENT CLOCKS: Python re-reads
-- config/policy.json on its mtime, and the Go gateway loads once at boot and swaps only on
-- POST /reload. A brain that exists in the file and not in the running gateway is denied by
-- P0:unknown-namespace while every Python surface shows it as real -- the state that reads
-- as "created" and behaves as "broken". So the create path asserts the gateway's OWN
-- reported sha matches the bytes written, and stores both sides here. A row with
-- `reload_ok = 0` is a brain that is `pending`, not created, and the product must say so.
--
-- WHY THE PROFILE CARRIES A CONTENT HASH. CLAUDE.md's loosening paragraph names exactly
-- this discipline for standing grants -- `grants.content_sha256` hashes the grant's TERMS
-- so revoking it does not retroactively rewrite the history of every write it authorised.
-- A profile is the same kind of object: a NAME whose meaning can change under you. Editing
-- the `default` profile must not silently re-permission six brains, and `openassist brains
-- drift` can only report what would change because the hash of what was actually applied
-- is recorded here.
--
-- `warrant` IS THE EVIDENCE, RETAINED. When the classifier proposes a brain it does so on
-- arithmetic -- N items over M days that retrieve below a floor from the existing brains --
-- and the ids and the measured p@5 go in here as JSON. "A write nobody can reconstruct is
-- not audited because someone said the word audited."

CREATE TABLE IF NOT EXISTS brain_lifecycle (
  id                   INTEGER PRIMARY KEY,
  ts_ms                INTEGER NOT NULL,
  -- 'create' | 'retire' | 'restore' | 'rename' | 'merge' | 'split'
  -- The last three are specified in the dynamic-brains design and NOT built yet:
  -- they need the journalled resumable remap, which is its own
  -- piece of work. The vocabulary is open here so that landing them is a new verb rather than a
  -- migration.
  verb                 TEXT    NOT NULL,
  ns                   TEXT    NOT NULL,
  target_ns            TEXT,                -- the other side of a rename or a merge
  profile              TEXT,
  profile_sha256       TEXT,
  policy_sha256_before TEXT,
  policy_sha256_after  TEXT,
  reload_ok            INTEGER NOT NULL DEFAULT 0,
  -- 'owner' | 'classifier' | 'job'. A RUN may never appear here: a run that can mint a
  -- namespace can mint one with a policy profile of its choosing, which is a policy engine
  -- inside the agent. This does not contradict the internal-free loosening -- brain WRITES
  -- flow with an audit trail; brain CREATION is a configuration change, and configuration
  -- is the thing that decides what flows.
  actor                TEXT    NOT NULL DEFAULT 'owner',
  approval_id          INTEGER,
  trace_id             TEXT,
  warrant              TEXT,                -- JSON: the ids and the measurement, retained
  reason               TEXT,                -- the owner's own words, or the failure's
  -- Copied deliberately from `grants` (018_n4_grants.sql:35-51), whose revoke surface says
  -- "used 14 times, last tonight 02:10" rather than showing a bare toggle. A brain nobody
  -- has used in three weeks is a merge candidate, and only these columns can say so.
  note_count_at        INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_brain_lifecycle_ns ON brain_lifecycle(ns, ts_ms DESC);
