-- Chunks, and the four-part key that decides when one needs re-embedding.
--
-- THE UNIT IS THE CHUNK, NOT THE NOTE, and the memory design pinned that before any
-- of this was built. A long-running decision note can run to ~160KB — well past
-- the 64KB per-note render cap — while every embedding model here tops out around 8k tokens,
-- and Ollama TRUNCATES silently rather than refusing. A note-level embedding of a long-running
-- tracker note would therefore be an embedding of its first few percent, scoring confidently on
-- content it never read. The synthetic corpus cannot see this at all: its largest note is 605
-- bytes, so every note fits whole and the failure is invisible in the bands.
--
-- THE VECTORS DO NOT LIVE HERE. `vec0` is a virtual table provided by a loadable extension,
-- and putting `CREATE VIRTUAL TABLE … USING vec0` in a numbered migration would make
-- `openassist migrate` — and therefore opening the database at all — fail hard on any interpreter
-- where the extension is missing. That is not a degrade, it is an unopenable database. So the
-- vec0 table is created lazily by `core/memory/embed.py` after a load-or-refuse check, and
-- this migration only creates plain SQLite that every build can read.
--
-- THE RE-EMBED KEY IS (sha256, ns, model, dims), and each part is a scar:
--
--  * sha256 — the note changed. Obvious, and not sufficient on its own.
--  * ns     — a note can be REHOMED without its bytes changing (`core/ingest.py` learned this
--             the hard way: hash-only change detection repaired nothing for the mis-filed
--             notes). The vector's partition key has to move with it.
--  * model  — vectors from two different embedders are not comparable. A model swap must force
--             a full re-embed rather than leaving a corpus half in one space and half in
--             another, which would rank by which half a note happened to be in.
--  * dims   — the same model name at a different dimensionality is a different space again.
--
-- And the fifth rule, which is not a column: **"this row has no vector" counts as changed.**
-- Migration 011 added `notes.tags` to a database with already-indexed notes and every one
-- kept NULL forever, because the incremental skip compares the FILE to the ROW and cannot see
-- that the ROW is missing something. `core/memory/index.py` documents that trap and says the
-- next column added will hit it. This is that column, and the embed pass therefore selects on
-- absence as well as on difference.

CREATE TABLE IF NOT EXISTS note_chunks (
  id          INTEGER PRIMARY KEY,
  note_id     INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
  ns          TEXT NOT NULL,          -- denormalised: the vec0 partition key needs it, and a
                                      -- join to reach the namespace of a vector is a join a
                                      -- KNN query cannot do inside its own predicate
  ord         INTEGER NOT NULL,       -- 0-based position within the note
  heading     TEXT,                   -- the h1>h2>h3 breadcrumb this chunk sits under
  text        TEXT NOT NULL,          -- what was embedded, exactly
  start_byte  INTEGER NOT NULL,       -- where it came from, so a hit can be rendered back to
  end_byte    INTEGER NOT NULL,       -- its window in the source note rather than to a prefix
  tokens      INTEGER NOT NULL DEFAULT 0,
  sha256      TEXT NOT NULL,          -- of the PARENT note, at the time this chunk was cut
  model       TEXT,                   -- which embedder; NULL until embedded
  dims        INTEGER,                -- and at what width
  embedded_ts INTEGER,
  UNIQUE (note_id, ord)
);

CREATE INDEX IF NOT EXISTS idx_note_chunks_note ON note_chunks(note_id);
-- The selection index for the embed pass: "which chunks in this namespace still need a
-- vector, under this model, at this width".
CREATE INDEX IF NOT EXISTS idx_note_chunks_todo ON note_chunks(ns, model, dims, embedded_ts);
