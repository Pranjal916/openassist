-- A PLUGIN WHOSE KEY ITS SERVICE REFUSED: its latest call came back 401 or 403 (`core.spaces.domain.failure.why` reads `refused`), from a chat, a task, a
-- space's watch read or the owner's Test. One row per plugin, written by whichever process ran the call (`core.tools.mcp_session`, where every answer
-- passes), and DELETED by the next call of that plugin that answered and when the owner stores a new key for it: the question is "does its key work now",
-- as `connector_state.last_error` asks it, and the event ledger keeps every failure. Display only (`core/plugins/adapters/keys.py`): the Plugins list, a
-- plugin's page, the Vault and a chat's tool row say "Key rejected · Replace" from it; nothing decides on it, so a row the agent wrote is a hint, never a gate.
CREATE TABLE IF NOT EXISTS plugin_key_refused (
  plugin TEXT PRIMARY KEY,
  at_ms  INTEGER NOT NULL,
  tool   TEXT NOT NULL
);
