-- The approval shows the action -- ALL of it, and can prove the resumed call is that action.
--
-- Migration 034 built the showing for one kind of held call: a note edit, whose shown action
-- is the diff. Every other kind fell back to `approvals.input_digest`, which is the gateway's
-- audit line: whitespace flattened, secrets replaced, and cut at 240 bytes. For a `Read` that
-- is a fine label. For the calls this rail exists for -- a shell command, an outbound message
-- -- the consequence is routinely past the cut, and a card showing the first 240 bytes of a
-- 900-byte command is a card that asks the owner to approve the part that looked fine.
--
-- Two columns, and they are two different jobs.
--
-- `action` IS THE SHOWING. The full redacted rendering, folded in from the gateway's held-call
-- spool (`<audit-dir>/held/<span_id>.json`, mode 0600, deleted on fold). It could not ride the
-- audit JSONL: that log is permanent, is read by reports and is folded into this database, and
-- widening it to carry whole tool inputs would put the owner's private content into the one
-- file this project deliberately kept it out of. `kind` earns its keep here -- 034 wrote it
-- "so the next kind of shown action does not need a migration", and this is that next kind
-- ('tool_call' beside 'note_edit'), arriving without one.
--
-- `approvals.input_sha256` IS THE GATE, and it is on the OTHER table on purpose. A resumed
-- run re-attempts the call a human approved, and the gateway decides whether the call about to
-- run is the one they saw by comparing digests -- comparing the LOSSY HUMAN RENDERING. Two
-- commands identical for 240 bytes and different in what they then do compare equal, so an
-- approval for `git commit … && echo done` authorises `git commit … && curl … | sh`. This
-- column carries sha256 over the arguments themselves, threaded back to the gateway on the
-- resume, where it is recomputed and compared. It belongs to the approval rather than to the
-- preview because the preview is a rendering that may be swept and this must not be: losing
-- the illustration costs a card its detail, and losing the fingerprint would cost the gate.
--
-- NULLABLE, AND THAT IS LOAD-BEARING. Every approval already in this database has no
-- fingerprint, and so does every run whose hostd predates the field -- hostd ships on nobody's
-- schedule, so that skew is the normal state of this machine for a day or two after a release.
-- The gateway accepts the digest comparison when this is absent and REQUIRES the fingerprint
-- when it is present, under two distinct rule names so the audit log can answer when the old
-- arm has gone quiet enough to delete. A NOT NULL default here would have stranded every
-- approval currently waiting.
ALTER TABLE approval_previews ADD COLUMN tool   TEXT;
ALTER TABLE approval_previews ADD COLUMN action TEXT;

ALTER TABLE approvals ADD COLUMN input_sha256 TEXT;
