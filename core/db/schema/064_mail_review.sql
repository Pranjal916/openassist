-- The mail-interpretation review: an evaluation against a sample of mail, to see what
-- the system makes of them.
--
-- A set of sample messages beside every claim `core/mail/parse.py` makes about each one,
-- and one row per verdict the owner, or anyone else grading, records. Those labels are the exit
-- criterion for the profiling work, so they have to OUTLIVE the process that collected
-- them; a review that lives in a scrollback is a review that has to be redone.
--
-- WHAT IS NOT IN HERE, DELIBERATELY: the message. `item` stores the note's namespace, path
-- and content hash, and the surface reads the message off disk at render time. Copying the
-- subject and body into SQLite would put the owner's mail in a second place with a second lifetime,
-- where deleting a note no longer deletes the copy and where the `mail` brain's `cloud: ask`
-- posture — which is enforced on the NAMESPACE — no longer covers it. `note_sha256` is what
-- makes that safe rather than merely tidy: a verdict recorded against a message that has
-- since been rewritten is a verdict about text nobody can see any more, and the surface can
-- now say so instead of showing a stale grade beside fresh content.
--
-- `claims_json` IS stored, and it is the other half of that argument. A claim is what this
-- system SAID, so it is ours; and a verdict is meaningless without the exact wording it was
-- a verdict on. Re-deriving claims at render time would silently re-grade the whole set the
-- next time the parser improves — the failure mode where a suite goes green because the
-- answer key moved.

CREATE TABLE IF NOT EXISTS mail_review_item (
  id           INTEGER PRIMARY KEY,
  set_id       TEXT    NOT NULL,
  ns           TEXT    NOT NULL,
  path         TEXT    NOT NULL,
  stratum      TEXT    NOT NULL,      -- human | bulk | sent, the sample's own strata
  note_sha256  TEXT    NOT NULL,
  claims_json  TEXT    NOT NULL,
  built_ms     INTEGER NOT NULL,
  UNIQUE (set_id, ns, path)
);

CREATE INDEX IF NOT EXISTS mail_review_item_set ON mail_review_item(set_id, id);

-- One verdict per (item, claim, grader). The grader is part of the key on purpose: the
-- session that builds a set pre-labels the claims whose ground truth is in the message
-- itself, and the owner's own verdict must be able to DISAGREE with that rather than
-- overwrite it or be blocked by it. `openassist mail score` reports per actor for the same
-- reason — a precision number that mixed the two would be a number nobody can defend.
CREATE TABLE IF NOT EXISTS mail_review_label (
  id         INTEGER PRIMARY KEY,
  item_id    INTEGER NOT NULL REFERENCES mail_review_item(id) ON DELETE CASCADE,
  claim_key  TEXT    NOT NULL,
  verdict    TEXT    NOT NULL CHECK (verdict IN ('right', 'wrong', 'unsure')),
  actor      TEXT    NOT NULL,
  reason     TEXT,
  decided_ms INTEGER NOT NULL,
  UNIQUE (item_id, claim_key, actor)
);

CREATE INDEX IF NOT EXISTS mail_review_label_item ON mail_review_label(item_id);
