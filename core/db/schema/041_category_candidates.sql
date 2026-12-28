-- The waiting room a synthesised category sits in before it is one.
--
-- WHY A CANDIDATE EXISTS AT ALL. An earlier measurement (040's header) settled that the nightly
-- pass must SYNTHESISE names rather than promote existing tags, because on a measured folder the
-- junk and the real categories share a frequency band and no threshold separates them. But a
-- name a model invented while reading ONE note is not a category -- it is that note's summary
-- wearing a category's clothes, and a vocabulary built that way grows one label per note and
-- organises nothing. So the fence is EVIDENCE ACROSS NOTES: a proposed name is recorded here,
-- and only when SUPPORT distinct notes have independently asked for it does it graduate into
-- `categories` and get written to disk.
--
-- The threshold is deliberately the same shape as the warrant arithmetic for a whole brain
-- (the dynamic-brains design: volume + measured cohesion) one rung down: a category is
-- cheaper than a brain, so it needs less evidence, but "more than one note wanted it" is the
-- floor below which the word means nothing.
--
-- WHY THE TAG IS NOT WRITTEN WHEN THE NAME IS PROPOSED. The first two notes to suggest
-- `meal-planning` would otherwise carry a tag for a category that does not exist and may
-- never -- an orphan label the vocabulary screen cannot explain and the seed's stoplist
-- cannot catch. Instead the proposal waits here, costs nothing, and on graduation the pass
-- BACKFILLS the tag onto every note that asked for it. That is also what makes the announce
-- honest: "I created `reading-list` tonight, from 4 notes" names its own evidence.
--
-- WHY (name, note_id) IS UNIQUE. A note re-examined on a later night must not be able to vote
-- twice for the same name. Support is `COUNT(DISTINCT note_id)` and the constraint is what
-- makes that count mean "how many notes", so a job restarted mid-batch cannot manufacture a
-- category out of one note read three times.

CREATE TABLE IF NOT EXISTS category_candidates (
  id          INTEGER PRIMARY KEY,
  -- The proposed label, already through `categories.valid_name` -- the grammar, the stoplist
  -- and the reserved-name check all run BEFORE a row lands here, so this table never holds a
  -- name that could not become a category.
  name        TEXT    NOT NULL,
  -- The note that asked for it. Kept as an id rather than a path because the backfill has to
  -- find the note again on a later night, and paths move when the owner reorganises in
  -- a notes app while a candidate is waiting.
  note_id     INTEGER NOT NULL,
  ns          TEXT    NOT NULL,
  path        TEXT    NOT NULL,
  proposed_ms INTEGER NOT NULL,
  -- Which run proposed it. The audit obligation for a self-organising memory is that every
  -- name it invented can be traced to the night and the model call that invented it.
  trace_id    TEXT,
  UNIQUE (name, note_id)
);

CREATE INDEX IF NOT EXISTS idx_candidates_name ON category_candidates(name);
