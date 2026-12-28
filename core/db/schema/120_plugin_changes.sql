-- What the owner changed on an installed plugin, one sentence per change, for its activity. `at` is epoch milliseconds. The console keeps the
-- newest `core.plugins.adapters.changes.KEEP` per plugin and leaves them when the plugin is removed: they are history.

CREATE TABLE IF NOT EXISTS plugin_changes (
  id     INTEGER PRIMARY KEY,
  plugin TEXT NOT NULL,
  at     INTEGER NOT NULL,
  says   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_plugin_changes_plugin ON plugin_changes(plugin, id);
