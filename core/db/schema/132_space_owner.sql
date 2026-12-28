-- What the owner chose about a space, beside its manifest and never in it (LLD-P3 §3): `space_layouts` holds the blocks they turned off (`hide`, a
-- JSON list of block ids, and `asks:` for the quick asks) and a name of their own (`title`, NULL when they gave none), one row per space, replaced
-- by each change and gone with its space. `space_drafts` holds a space asked for from a template and not yet accepted, which is what makes the card of
-- `checked:<name>` the owner's own (their title, a name that is free): one row per name, taken when the card is accepted and aged out after a day.

CREATE TABLE IF NOT EXISTS space_layouts (
  space      TEXT PRIMARY KEY REFERENCES spaces(name) ON DELETE CASCADE,
  hide       TEXT NOT NULL DEFAULT '[]',
  title      TEXT,
  updated_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS space_drafts (
  name       TEXT PRIMARY KEY,
  template   TEXT NOT NULL,
  title      TEXT NOT NULL,
  created_ms INTEGER NOT NULL
);
