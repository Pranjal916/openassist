-- The sentinel's own verdict on a call a conversation's mode held (`MODE:ask`, `MODE:plan`): `{decision, rule, irreversible, mac}` as
-- JSON, asked of the sentinel when the card is filed (`POST /verdict`, which spends and records nothing) and signed by it with the
-- approval key the room does not hold. `core/security/modeverdict.ordinary` reads it: an `ls` in an Ask chat is one tap, a call the
-- sentinel holds as irreversible asks for the password (rt-31).
--
-- NULLABLE: every other card has none, and a mode card filed before this migration, or whose sentinel could not be asked, has none;
-- such a mode card asks for the password (fails closed).
ALTER TABLE approvals ADD COLUMN sentinel_verdict TEXT;
