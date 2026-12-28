-- The space a conversation was filed under, or NULL for one in none.
--
-- A label for finding and grouping: the Chats pane's Spaces view and a space's own Chats tab read it. It decides nothing about what the
-- conversation may read or reach. Moving a chat into a space does not widen what its turns recall (memory scope is a separate, later
-- change), so the column is the only thing that moves. A space that is removed sets it back to NULL.
ALTER TABLE sessions ADD COLUMN space TEXT REFERENCES spaces(name) ON DELETE SET NULL;
