-- the vocabulary a self-organising memory grows into.
--
-- The rule is that ORGANISATION should grow by itself and be visible doing it: the
-- system says, in effect, "looking at your data, I organized it and created three more
-- categories", instead of staying inside the four static brains. A brain is the wrong unit for that and the repo already knew it --
-- the dynamic-brains design: "if `personal` already answers every pet question,
-- `pet` is a TAG, not a brain" -- because more buckets under a per-bucket retriever
-- measurably makes retrieval worse (17%@1 / 26%@5 when it was measured), while LABELS over a
-- flat corpus do not split anything.
--
-- A CATEGORY NEVER ENTERS config/policy.json, AND THAT IS THE WHOLE ARCHITECTURAL POINT.
-- Policy is read by two processes on two different clocks (Python re-reads on mtime; the Go
-- gateway loads at boot and swaps only on POST /reload), which is why creating a BRAIN is a
-- six-step handshake with a sha assertion and a rollback path. Anything that grows nightly
-- must not pay that: three new categories in one night would mean three reloads, three sha
-- assertions and three ways to leave a `pending` directory behind. Categories carry no
-- permission, so the two-clocks constraint never applies to them, and the nightly writer can
-- be a plain script.
--
-- WHY A TABLE WHEN `notes.tags` ALREADY EXISTS. The tags column is the membership and stays
-- the membership -- it is indexed in notes_fts2 at 4x the body weight, so a category written
-- as a tag is ranked TODAY with no retrieval change at all. What a tag cannot carry is the
-- three things that make a vocabulary visible rather than incidental: a DESCRIPTION (which
-- is what a classifier reads when choosing among an open set, and what the owner reads on the
-- card), a BIRTHDAY (so "born tonight" is a fact and not a guess), and PROVENANCE (did a
-- person write this, did the seed lift it, did the nightly pass invent it).
--
-- MEASURED BEFORE IT WAS BUILT, and the measurement changes what comes next. A folder of
-- notes imported from another tool can carry far more distinct tags than notes. A frequency list of them
-- mixes a handful of real subjects with English function words and code identifiers (will,
-- just, int, tmp) that an earlier export harvested into frontmatter, often MORE frequent than the subjects. So a
-- frequency threshold ALONE cannot tell a category from a word, no matter where it is set,
-- and the seed below uses a floor, a ceiling and a stoplist and STILL only claims to be a
-- starting vocabulary. The consequence for what comes next is the important half: a nightly
-- pass that merely promotes existing tags would inherit this junk and call it curation. It
-- has to SYNTHESISE, and the gate for that work is categories that did not already exist as
-- tags.

CREATE TABLE IF NOT EXISTS categories (
  id          INTEGER PRIMARY KEY,
  -- The label as it appears in `notes.tags`. UNIQUE because the tag string IS the join key:
  -- there is no membership table on purpose (see the header), so two rows claiming one name
  -- would be two descriptions for one set of notes.
  name        TEXT    NOT NULL UNIQUE,
  -- What it means, in the owner's language. Empty is honest and common at birth: the seed
  -- cannot know, and a fabricated description is worse than none because a classifier would
  -- read it. The nightly pass fills these in.
  description TEXT    NOT NULL DEFAULT '',
  -- When this category came into existence. For a seeded one that is the earliest carrying
  -- note, so a vocabulary lifted from an existing vault does not all claim to be born on
  -- the night it was seeded -- "born tonight" has to be true or the growing list is theatre.
  born_ms     INTEGER NOT NULL,
  -- 'seed' | 'owner' | 'curator'. Provenance, and it is what makes the announce loop
  -- honest: only a `curator` row is something the system decided, and only those belong in
  -- the briefing's "I created N categories" sentence.
  source      TEXT    NOT NULL DEFAULT 'seed',
  -- The run that created it, when a run did. NULL for the seed and for the owner.
  trace_id    TEXT
);

CREATE INDEX IF NOT EXISTS idx_categories_born ON categories(born_ms DESC);
