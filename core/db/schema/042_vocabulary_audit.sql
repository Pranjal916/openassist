-- The seed gets audited, because 70% of it was not a vocabulary.
--
-- WHAT DRIVING IT FOUND. An earlier pass seeded a vocabulary of categories from the tags
-- already in a vault behind a floor, a ceiling, a grammar and a stoplist, and shipped
-- claiming to be "a starting vocabulary". The first run of the nightly pass over a copy of
-- such a vault filed a note under a PERSON'S FIRST NAME, another under a company's brand, and two
-- algorithm notes under `pattern`. Reading the whole list back is the part that mattered
-- (the subjects below are illustrative of the shape):
--
--   real subjects:  a handful of hobbies and household topics, automation,
--                   observability...
--   code leftovers: len, res, curr, mid, array, json, http, string, loop, bucket, count,
--                   main, step, write, value, key, file, status, system, test, meta
--   plain English:  back, best, high, new, one, two, name, date, month, months, year, years,
--                   weeks, take, share, round, word, tomorrow, window
--   proper nouns:   a few people's first names, a place name, and several company
--                   and consumer brands
--
-- Only a minority of them name a subject someone files notes under. The
-- seed's own header already predicted the shape of this -- "a frequency threshold ALONE cannot
-- tell a category from a word" -- and then the seed shipped on a frequency threshold plus a
-- stoplist anyway. What it could not predict is that a NIGHTLY PASS makes the junk worse
-- rather than inert: an unaudited vocabulary sitting in a table is a bad screen, but an
-- unaudited vocabulary that a classifier assigns from every night writes that junk onto notes.
--
-- WHY THIS IS A MODEL AND THE SEED WAS NOT, stated because the standing rule is "never use a
-- model where a script works". A script was tried, measured, and did not work: floor, ceiling,
-- grammar and stoplist admitted `len` and a person's NAME, and would keep admitting them,
-- because
-- deciding whether a word names a SUBJECT rather than an incidental token is a judgment about
-- language and not about frequency. The alternative -- extending the stoplist until this
-- particular vault is clean -- is a filter that has learned one corpus and will fail on the
-- next one. So the judgment is a model's, fenced the way every other model in this codebase
-- is fenced: it may only retire rows whose `source` is 'seed' (never a name the owner wrote or
-- a name a previous night earned), it may never retire more than RETIRE_CEILING of the list in
-- one pass, and every retirement is recorded here rather than deleted.
--
-- WHY RETIRE AND NOT DELETE. Membership lives in `notes.tags` and nothing here touches it, so
-- retiring `len` leaves every note that carries the tag exactly as it was -- the word simply
-- stops being a CATEGORY. That makes this both reversible (`openassist memory categories
-- --restore <name>`) and honest: the audit can be read back and disagreed with, which a DELETE
-- would make impossible.

ALTER TABLE categories ADD COLUMN retired_ms INTEGER;

-- Why, in the auditor's words. Read on the vocabulary screen beside the name, so a
-- disagreement is one the owner can actually have.
ALTER TABLE categories ADD COLUMN retired_reason TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS idx_categories_live ON categories(retired_ms);
