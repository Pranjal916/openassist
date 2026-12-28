-- WHERE THE TELEMETRY MIRROR HAS GOT TO (core/db/otlp_mirror.py).
--
-- One row per mirror, named: `last_id` is the highest `events.id` the collector has acknowledged
-- (or the mirror has deliberately passed over). It is written only after a 2xx, so a restart
-- resumes at the first row the collector has not seen. ADDITIVE: a previous release opened
-- against this database never reads it.
CREATE TABLE IF NOT EXISTS obs_cursor (
  name       TEXT    PRIMARY KEY,
  last_id    INTEGER NOT NULL,
  updated_ms INTEGER NOT NULL
);
