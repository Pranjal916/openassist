-- The skills registry substrate.
--
-- A config surface without a registry substrate underneath it gets built twice. The goal is a
-- marketplace tab with a vetting button; the order that makes that survivable is registry ->
-- blocking gate -> tab -> hub, and this is step one.
--
-- IDENTITY IS THE CONTENT HASH, NOT THE NAME AND NOT THE VERSION. The Agent Skills format we
-- adopt verbatim has no version field at all; its own example puts `version: "1.0"` inside a
-- free-form `metadata` map, which makes it a string an author types and nothing validates. A
-- registry keyed on that is keyed on a claim. So the primary key is a sha256 over EVERY file
-- in the bundle -- `scripts/extract.py` is as much the skill as its prose is -- which is the
-- same argument `006_proposals_and_artifact_reviews.sql` already makes for artefacts ("the same bytes under a new name
-- are the same artefact"), applied to a directory.
--
-- The consequence worth stating: a renamed skill with identical bytes is the SAME skill and
-- costs zero tokens to re-review; a one-character edit to a bundled script is a NEW skill and
-- gets reviewed. That is the property the whole marketplace story rests on, and it is why the
-- verdict is not duplicated here -- it lives in `artifact_reviews`, keyed by this same hash,
-- which is the join that makes the gate work without a second store.
--
-- Two comparable projects reached this independently (one hashes the whole skill path and keys its
-- scan cache on it; the other records integrity + package hashes at install), and the marketplace
-- incident is the argument for the rule we take from neither of them: TRUST THE CONTENT,
-- NEVER THE PUBLISHER. The malicious skills found in the wild arrived through accounts that
-- passed publisher verification, and the official MCP registry verifies namespaces while
-- still not tying a name cryptographically to a binary.

CREATE TABLE IF NOT EXISTS skills (
  bundle_sha256   TEXT PRIMARY KEY,          -- sha256 over every file in the bundle
  name            TEXT NOT NULL,             -- frontmatter/dirname; a LABEL, not an identity
  source          TEXT NOT NULL,             -- builtin | authored | imported | hub:<name>
  source_ref      TEXT,                      -- URL / path / proposal id it arrived through
  origin_note     TEXT,                      -- how a human would explain where it came from
  claimed_version TEXT,                      -- metadata.version verbatim; shown, never trusted
  installed_ms    INTEGER NOT NULL,
  installed_by    TEXT NOT NULL,             -- 'owner' | 'proposal:<id>' -- never a job
  -- OFF on arrival, and this default is load-bearing. Installing and enabling are two
  -- decisions, exactly as `core/proposals.py` separates accepting from applying, and for the
  -- same reason recorded there: a single mistaken keystroke could otherwise put a downloaded
  -- skill into every run.
  enabled         INTEGER NOT NULL DEFAULT 0,
  -- A new row plus a pointer, never an UPDATE: skill history is the evidence base any future
  -- retirement proposal gets argued from, and an in-place update destroys it.
  superseded_by   TEXT
);

CREATE INDEX IF NOT EXISTS idx_skills_name ON skills(name);
CREATE INDEX IF NOT EXISTS idx_skills_enabled ON skills(enabled);

-- The blocked prerequisite this closes, and the reason it is one column holding a HASH rather
-- than a name: the evals design records that "nothing records this today, and an uninstrumented
-- skill reads as never-fired, manufacturing retirement evidence for healthy skills". A name
-- would make a retirement report unable to distinguish "this skill fired 40 times" from "four
-- versions of it fired ten times each", and the second is the interesting case.
--
-- INSTRUMENT BEFORE THRESHOLDING. No usage-based retirement proposal ships in the same change
-- as the instrumentation, because a proposal computed over an uninstrumented population
-- proposes deleting the skills that work.
ALTER TABLE events ADD COLUMN skill TEXT;

-- The second clock for skills, and it is a DIFFERENT question from the dependency one. OSV
-- has no advisory against a prose instruction, so there is nothing to ask the world about a
-- skill's bytes. What can be re-asked is *"would today's scanner still pass this bundle?"* --
-- which fires when WE learn a new pattern, not when the world learns something, and re-examines
-- every installed skill without re-reading a byte.
--
-- Recorded per row so a verdict is attributable to the scanner that produced it: without this,
-- "reviewed and clean" cannot be distinguished from "reviewed by a scanner that did not yet
-- know about markdown-image exfiltration", and those are very different sentences to show
-- someone about a skill they are about to enable.
ALTER TABLE artifact_reviews ADD COLUMN scanner_version INTEGER;
