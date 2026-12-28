-- An area the owner sealed that no space owns (health, home, money: `config` names them, no space does). A space's own area is sealed by its layout (`space_layouts.memory_sealed`, 145); this is the
-- same seal for the rest, so sealing is per area and not only per space. A row is a sealed area; opening it deletes the row. `core.memory.app.spacescope` reads both: a sealed area is shut to
-- every chat but one started in the space that owns it, and nothing owns these, so a sealed area of this table is shut to every chat. The owner's pages and curation read all of them.
CREATE TABLE IF NOT EXISTS area_seals (
  area       TEXT PRIMARY KEY CHECK (area != ''),
  updated_ms INTEGER NOT NULL
);
