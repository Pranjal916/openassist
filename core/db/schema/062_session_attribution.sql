-- the honesty column. `overhead` (056) drew ONE line — the owner's or the control
-- plane's own — and that was the whole fix until this measurement: a large share of
-- sessions are the release smoke test, and `overhead` cannot say so, because it collapses
-- the smoke test and every OTHER machine-shaped call (a curl poke, a driven Playwright
-- session hitting this door by hand, a bench probe) into the same bit. A usage number
-- computed from `overhead = 0` is honest about the owner; one computed from
-- `overhead = 1` conflates a scheduled release check with a build session testing "add
-- 2+4" by hand, so test chats from a development instance end up counted as the owner's
-- usage.
--
-- THREE VALUES, NOT TWO. 'owner' | 'smoke' | 'test_poke'. Absent means 'owner', matching
-- `overhead`'s own convention exactly: every row written before this migration is the owner's,
-- because a person typing into a chat box has no way to send a `openassist` envelope and no
-- reason to want one (`core.loop.openai_compat._is_our_own_work`'s own argument, one
-- migration later).
--
-- THE BACKFILL IS THE SAME DERIVATION `overhead`'s OWN MIGRATION (056) MADE, SPLIT IN
-- TWO. Nothing new is inferred about a row's content — every row this touches was
-- already asserted `overhead = 1`, i.e. already NOT the owner's, by 056's own rule. This
-- migration only subdivides that existing claim using the identical fingerprint 056 used
-- to make it: the smoke prompt's exact opening clause, through the door only the smoke
-- test uses. Rows matching both halves become 'smoke'; every other `overhead = 1` row
-- becomes 'test_poke' — SAID PLAINLY, because it is a re-labelling of an existing flag,
-- not a new guess: those rows were already known to be machine work and this migration
-- cannot recover which specific machine call made each one, so anything not fingerprinted
-- as the release smoke test is filed as the more general, more conservative bucket. A
-- deployed instance that has been running since before 062 gets an honest split of what
-- it already had; nothing it did not already know is claimed here.

ALTER TABLE sessions ADD COLUMN attribution TEXT NOT NULL DEFAULT 'owner';

UPDATE sessions SET attribution = 'smoke'
 WHERE overhead = 1
   AND source = 'openai'
   AND title LIKE 'Use your Bash tool to run exactly this command%';

UPDATE sessions SET attribution = 'test_poke'
 WHERE overhead = 1
   AND attribution = 'owner';
