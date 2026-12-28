-- The spaces the owner has installed (LLD-P3 §3): the manifest as `core.spaces.domain.manifest` parsed it, written back canonical, and the source
-- that installed it. One row per space, replaced by a reinstall and deleted by a removal; `installed_at` is epoch milliseconds.

CREATE TABLE IF NOT EXISTS spaces (
  name         TEXT PRIMARY KEY,
  manifest     TEXT NOT NULL,
  source       TEXT NOT NULL CHECK (source <> ''),
  installed_at INTEGER NOT NULL
);
