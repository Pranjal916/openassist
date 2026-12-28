-- The owner's verdict on the taste rubric's verdict.
--
-- The rubric in core/taste.py scores a journey's trail against five Nielsen-class
-- criteria. Its weights are ARGUED, not fitted — no UX calibration labels exist anywhere
-- in this repository — so until enough of these rows exist the score is published as
-- `judge-provisional` and never as truth.
--
-- What is stored is deliberately NOT a score of the owner's own. Asking a person for a
-- number invites them to reproduce the rubric, which measures nothing but their patience.
-- Asking whether they AGREE with a verdict whose evidence they can see measures the only
-- thing that matters: whether this rubric is a proxy for their taste or for its author's.
-- The disagreement rate is the calibration.
CREATE TABLE IF NOT EXISTS taste_verdicts (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         INTEGER NOT NULL,
  -- Which goal's trail was being judged.
  journey    TEXT    NOT NULL,
  -- Which of the five criteria. Not constrained to a list: a criterion renamed later
  -- must leave its old verdicts readable rather than orphaning them, and a FK to a
  -- tuple that lives in Python would be a schema that lies about where the truth is.
  criterion  TEXT    NOT NULL,
  -- What the machine said at the time, 0.0-1.0, so a verdict stays interpretable after
  -- the rubric's constants move. NULL where the criterion did not apply.
  machine    REAL,
  agrees     INTEGER NOT NULL DEFAULT 0,
  note       TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_taste_verdicts_journey ON taste_verdicts (journey, criterion);
