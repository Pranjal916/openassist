-- Standing cloud grants, as rows rather than as booleans in a config file.
--
-- The cloud dial (policy v3) gives finance/health the posture "ask": cloud only with a
-- grant the owner tapped. The requirement: a runner that asks for approval
-- at night because it needs to read them should not be left blocked and waiting in the
-- morning; once it has the grant it does not need to ask. Standing, revocable, audited —
-- which is a row with a lifecycle, not a flag.
--
-- `principal`   who holds the grant: 'owner:interactive' (chat/CLI/API, a human present)
--               or 'job:<name>' (the scheduler's unattended runs). Principal-typed on
--               purpose (the expert bench's recommendation): 'agent:curator' and
--               'connector:gmail' become new rows later, not new tables.
-- `ns`          which brain it opens. One grant is one (principal, ns, scope) — a grant
--               for finance says nothing about health.
-- `scope`       'cloud' is the only scope v1 issues: "this principal's prompts in this
--               namespace may go to the cloud model via hostd". It does NOT widen tool
--               egress — may_leave_box and the gateway's may-not-leave-box rule are separate and
--               key (ADR-010 amendment).
-- `revoked_ms`  NULL = live, the approvals table's decided_at idiom inverted. Revoking
--               writes a timestamp and the row STAYS: re-granting later is a new row, so
--               the table is its own history and "when could this principal reach cloud"
--               has an answer.
-- `approval_id` provenance: the one-tap approval that created this grant. A grant is
--               only ever born at the approval chokepoint — there is no bare create
--               endpoint — so every row traces to a human decision it can show.
-- `last_used_ms` / `use_count`
--               usage evidence, stamped at route time by core/run.execute_task: the
--               revoke surface shows "used 14 times, last tonight 02:10", not a bare
--               toggle. Stamped at route time rather than completion because the
--               evidence question is "was cloud AUTHORIZED by this grant" — a crashed
--               run still used it.
--
-- events stays at exactly 20 columns. Nothing here touches it.

CREATE TABLE IF NOT EXISTS grants (
  id           INTEGER PRIMARY KEY,
  principal    TEXT    NOT NULL,
  ns           TEXT    NOT NULL,
  scope        TEXT    NOT NULL DEFAULT 'cloud',
  granted_ms   INTEGER NOT NULL,
  revoked_ms   INTEGER,
  decided_by   TEXT    NOT NULL DEFAULT 'owner',
  approval_id  INTEGER,
  last_used_ms INTEGER,
  use_count    INTEGER NOT NULL DEFAULT 0
);

-- One LIVE grant per key; history keeps every revoked one beside it.
CREATE UNIQUE INDEX IF NOT EXISTS ux_grants_live
  ON grants(principal, ns, scope) WHERE revoked_ms IS NULL;

-- Which grant would this approval mint? Set on the `cloud-ask-needs-grant` rows core writes;
-- the gateway's own approval rows leave it NULL.
ALTER TABLE approvals ADD COLUMN principal TEXT;

-- Usage evidence from the other side: which grant let this run go to cloud.
ALTER TABLE runs ADD COLUMN grant_id INTEGER;
