-- The browser sessions signed out on purpose (`POST /logout`), so a copy of the cookie stops counting at once and not at its expiry.
-- The cookie is a signed `<sid>.<expiry>.<sig>` and the server keeps no session table (`core/surfaces/ui.mint_session`); this is the one
-- thing it keeps: the sid of each session signed out, until that session would have expired anyway (`core/security/signedout.py` prunes
-- past `expires_ms` on every sign-out). Written by the console's `logout` alone, read by `proved_session` on every cookie it verifies.
-- A row is an id and a time, never a credential: the signature is not kept.
CREATE TABLE IF NOT EXISTS revoked_sessions (
  sid        TEXT PRIMARY KEY CHECK (sid != ''),
  expires_ms INTEGER NOT NULL,
  revoked_ms INTEGER NOT NULL
);
