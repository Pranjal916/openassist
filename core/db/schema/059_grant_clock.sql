-- The grant clock: expiry, and re-confirmation after idle.
--
-- ADR-010 recorded the trigger when grants were born: the moment this surface is
-- reachable from anything but loopback, "grants gain expiry plus re-confirmation on
-- first use after idle". That is pulled forward as a standing property rather
-- than an ingress contingency: a loosening that outlives the need it answered is the
-- failure sealing exists to prevent, and a grant nobody has used in a week should cost
-- one tap to wake, not zero. The values (30-day expiry, 7-day idle) are design-time
-- choices recorded beside the enforcement in `core/security/grants.py`.
--
-- `expires_ms` — the hard end. `live()` stops returning the row after it; the next
-- cloud ask pauses again. NULL means a row written before this migration by an
-- unmigrated writer — read as eternal by the reader, which is why the backfill below
-- stamps every unrevoked row so that population is empty from day one.
--
-- `reconfirmed_ms` — the newest re-confirming tap, when there has been one. The idle
-- clock anchors on the freshest evidence of consent-or-use:
-- COALESCE(last_used_ms, reconfirmed_ms, granted_ms). `granted_ms` stays the birth
-- stamp forever — `content_sha256` hashes it as a term of the grant, and a
-- re-confirmation continues a permission rather than minting a new one.

ALTER TABLE grants ADD COLUMN expires_ms     INTEGER;
ALTER TABLE grants ADD COLUMN reconfirmed_ms INTEGER;

-- Every standing grant gains the clock at upgrade: granted_ms + 30 days. A row already
-- past that mark goes dormant at the next route — one tap wakes it, which is the point.
UPDATE grants SET expires_ms = granted_ms + 2592000000 WHERE revoked_ms IS NULL;
