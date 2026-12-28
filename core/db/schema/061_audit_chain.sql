-- The audit chain's external anchor (mark1 loss b). The gateway now hash-chains its
-- decision log — each JSONL line's `prev` is the SHA-256 of the line before it — and
-- `core.security.audit.ingest` verifies the chain as it reads. What it has verified is
-- anchored HERE, in the other store on the other write path: the head hash at the
-- cursor's position. Rewriting the file and recomputing every hash forward still
-- disagrees with this row. NULL for the memwrite sidecar log, which shares the cursor
-- table and carries no chain.
ALTER TABLE audit_cursor ADD COLUMN head_hash TEXT;
