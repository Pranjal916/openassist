-- An MCP tool-manifest verdict is keyed by the manifest's DIGEST, not by a file's bytes.
--
-- Until now `artifact_reviews.hash` held the sha256 of a tracked manifest FILE (or, for an
-- installed server, the store's digest), so the same server had two identities depending on
-- where it was read from, and `vet`/`gate` could only see the tracked directory. One
-- identity now: `manifest_digest` is `digest_of` the parsed manifest (canonical JSON), the
-- same for both sources, and the gate and the weekly recheck look a verdict up by it.
--
-- OLD ROWS ARE MARKED STALE, NOT RE-KEYED. A `tool_manifest` row written before this
-- column keeps NULL here, so nothing matches it: the gate says "never vetted" and a person
-- vets again. Re-keying would mean hashing a file that may have moved on since it was
-- vetted and attaching a verdict to bytes nobody looked at; a re-vet is one command per
-- server and no server launches on this build.
ALTER TABLE artifact_reviews ADD COLUMN manifest_digest TEXT;
CREATE INDEX IF NOT EXISTS idx_artifact_reviews_digest ON artifact_reviews(manifest_digest);
