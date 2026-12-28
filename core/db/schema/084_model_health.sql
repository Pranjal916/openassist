-- One row per chain member the room has called: when it may be asked again, why it may not
-- be asked now, and when it last answered. Written by the room after a model call
-- (core/inference/chain.py), read by the selector and by GET /api/v1/models/chain. A row whose
-- `unavailable_until_ms` is past is a model that may be tried again; nothing deletes it.
CREATE TABLE IF NOT EXISTS model_health (
    model TEXT PRIMARY KEY,                 -- `<slug>/<model>`, the chain's own spelling
    unavailable_until_ms INTEGER,           -- epoch ms; NULL or past means callable now
    reason TEXT,                            -- rate-limited / dead / timed out / unreachable / failing
    last_ok_ms INTEGER,                     -- the last call it answered
    last_error TEXT                         -- one short line, never a provider body
);
