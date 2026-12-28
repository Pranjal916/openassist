-- `owner` stops being what this table writes when it learned nothing.
--
-- 062 added `attribution` with `DEFAULT 'owner'` and said so in terms: "Absent means
-- 'owner', matching `overhead`'s own convention exactly: every row written before this
-- migration is the owner's, because a person typing into a chat box has no way to send a `openassist`
-- envelope and no reason to want one." That reasoning is sound about the rows 062 could
-- see and it does not survive contact with the door it was aimed at. Measured read-only
-- over a live database, most sessions carry `owner`, and
-- every one of them is this DEFAULT rather than a signal -- including ad-hoc drives
-- that reached the vault, one of which appended a figure to a note whose provenance
-- line therefore names an eval probe.
--
-- THE REASON THE DEFAULT CANNOT BE REPAIRED BY PICKING A BETTER GUESS. This system is
-- single-tenant behind one bearer token, so a real browser and a `curl` present the
-- identical credential and nothing at the door can tell them apart. `core/api/v1/_base.py`
-- reached that conclusion already, for the approvals ledger, and acted on it: `_decider`
-- records "the holder of this API token, arriving from here" and its docstring says why --
-- "not 'the owner', which is what every approval row used to claim regardless of caller".
-- This migration makes the sessions table stop making the stronger claim on the weaker
-- evidence. It is not a new judgement; it is the same one, applied where it was missed.
--
-- THE RELABEL IS NOT A GUESS EITHER, AND IT IS THE SAME MOVE 062 MADE. 062 subdivided rows
-- already asserted `overhead = 1` and said plainly that it "cannot recover which specific
-- machine call made each one", so it filed them under the more conservative bucket. This
-- does that in the other direction: these rows were never ESTABLISHED as the owner's, some
-- are known bad by inspection, and nothing in the schema can separate the real ones from
-- the defaults. `unverified` is the bucket that exists to say exactly that. Rows already
-- carrying `smoke` or `test_poke` are untouched -- those are declarations, and a
-- declaration is evidence.
--
-- WHAT THE TRIGGERS ARE FOR. `core/types.py` has stated the asymmetry rule in prose since
-- it was written -- "a declaration may only ever move a session OUT of `owner`, never into
-- it" -- and `core/loop/openai_compat.py` violated it in a single line for months by
-- passing a literal 'owner' whenever a turn was not our own work. Prose cannot stop the
-- next one. After this, `owner` is not a birth state at all: no INSERT can produce it,
-- whatever it passes or omits, so the column's `DEFAULT 'owner'` becomes unreachable
-- rather than merely unused, and it is left in place because rewriting a column default in
-- SQLite means rebuilding a table that `runs` and `messages` both point at -- real risk to
-- a live database for a clause nothing can now reach.
--
-- The second trigger is what keeps `owner` meaningful rather than merely rare: a session
-- becomes the owner's only through `core.shell.sessions.claim`, which stamps WHO claimed it and
-- WHEN, and the constraint is that the bucket and its receipt cannot come apart. Same
-- lesson `core/security/approvals.py` records for `decide()`: "`by` IS REQUIRED, AND THAT
-- IS THE FIX. It used to default to 'owner', so ..." -- that module learned this already.

ALTER TABLE sessions ADD COLUMN attribution_claimed_ms INTEGER;
ALTER TABLE sessions ADD COLUMN attribution_claimed_by TEXT;

UPDATE sessions SET attribution = 'unverified' WHERE attribution = 'owner';

CREATE TRIGGER IF NOT EXISTS sessions_owner_is_not_a_birth_state
AFTER INSERT ON sessions WHEN NEW.attribution = 'owner'
BEGIN
  SELECT RAISE(ABORT, 'owner is not a birth state: a door cannot establish it, only sessions.claim() can');
END;

CREATE TRIGGER IF NOT EXISTS sessions_owner_carries_its_receipt
AFTER UPDATE OF attribution ON sessions
WHEN NEW.attribution = 'owner'
 AND (NEW.attribution_claimed_ms IS NULL OR COALESCE(NEW.attribution_claimed_by, '') = '')
BEGIN
  SELECT RAISE(ABORT, 'a session becomes the owner''s only through claim(), which stamps who and when');
END;
