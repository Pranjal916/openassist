-- THE PLUGINS THE OWNER SET FOR EVERY CHAT. A plugin a space names is that space's, and only chats filed under the space see it; a row here
-- makes such a plugin work in every chat too. A plugin no space names works in every chat with or without a row (`core/spaces/domain/reach.py`). `source` is
-- the plugin's source as a space's manifest names it (`checked:<name>`, `registry:<name>`). One row per marked plugin, kept until the owner clears the mark;
-- the console writes it (`core/spaces/adapters/reach.py`), and each chat turn reads it to decide which plugins it is offered (`core/context/sources.py`).
CREATE TABLE IF NOT EXISTS plugin_everywhere (
  source     TEXT PRIMARY KEY CHECK (source != ''),
  updated_ms INTEGER NOT NULL
);
