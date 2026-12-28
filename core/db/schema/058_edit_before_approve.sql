-- What an approval AUTHORISED, when that is not what it showed.
--
-- Edit-before-approve: the owner can change the arguments of a paused call before
-- approving it, and the change lands in three places at once — this row (the record),
-- a fresher `pending_approval` checkpoint (what the resume executes or forwards), and
-- the resumed prompt (what the cloud model is told to re-issue). The gateway then spends
-- the approval by recomputing sha256 over the arguments the model actually re-issues and
-- matching it against `amended_sha256` — the same one-shot match it has always run, with
-- the amended fingerprint standing where the original one did.
--
-- `input_digest` / `input_sha256` ARE NOT TOUCHED by an amendment, and that is the
-- integrity argument re-made for an edited action: they stay what the owner was SHOWN,
-- these two columns are what the owner AUTHORISED, and a row where the pair differ says
-- "edited" on its face. NULL on both means what every row before this migration means —
-- approved exactly as shown.
--
-- `amended_json` is the full amended argument object, canonical-encoded by
-- `core.security.fingerprint.canonical_json` (the Python twin of the gateway's encoder),
-- so the recorded text is byte-identical to what the fingerprint was computed over.

ALTER TABLE approvals ADD COLUMN amended_json   TEXT;
ALTER TABLE approvals ADD COLUMN amended_sha256 TEXT;

-- The raw arguments of a HELD call, spooled by the gateway beside the redacted rendering
-- it already sends (migration 050's `action`). The rendering exists so a human can READ
-- the action; this column exists so a human can EDIT it — an editor over redacted text
-- would execute the redaction marker as if it were the argument. Loosening of the
-- "tool_input is never logged" rule, ADR-010 style: held calls only (the gateway writes
-- the spool solely on need_approval decisions), bounded at the spool (64 KiB), owner-only
-- database on a single-user machine. Trigger to revisit: this database ever leaving the
-- box, or a second reader appearing.
ALTER TABLE approval_previews ADD COLUMN arguments TEXT;
