-- The vector arm is gone: nothing embeds notes and nothing searches by meaning, so the chunk
-- table the embed pass filled has no writer and no reader.
--
-- `note_vectors`, the sqlite-vec virtual table, is LEFT where an old database has one: dropping
-- a virtual table needs its module loaded, this migration runs on a plain connection, and the
-- table is inert once nothing loads `vec0`.
DROP INDEX IF EXISTS idx_note_chunks_cut;
DROP INDEX IF EXISTS idx_note_chunks_todo;
DROP INDEX IF EXISTS idx_note_chunks_note;
DROP TABLE IF EXISTS note_chunks;
