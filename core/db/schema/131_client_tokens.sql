-- The tokens an OpenAI-compatible client is given (Settings > Advanced; wall W11) are NOT kept in this database. They were a table here, and this database is on the state
-- volume the agent writes: one INSERT of a sha256 made the agent a token of its own, and one UPDATE of `revoked_ms` brought a revoked one back. They are `client-tokens.json` on the
-- policy volume, which only the console writes (`core/security/client_tokens.py`). The migration number stays so the sequence has no gap; it creates nothing.
SELECT 1;
