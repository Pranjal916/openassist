-- The area a removed space named, kept for each conversation that was filed under it. Removing a space sets `sessions.space` to NULL (126) and drops its layout (132), so nothing
-- else would say whose those conversations were: the owner could seal the area (`area_seals`, 148) and its raw turns would still come back through the conversation search of
-- every other chat. `core.spaces.adapters.store.remove` writes a row for each chat in the same transaction as the removal; `core.memory.app.spacescope.closed_to` shuts them with the area.
-- A row is one conversation and goes with it. A space removed before this has no rows: its chats stay as they were, searchable.
CREATE TABLE IF NOT EXISTS removed_space_chats (
  session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
  area       TEXT NOT NULL CHECK (area != ''),
  removed_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_removed_space_chats_area ON removed_space_chats(area);
