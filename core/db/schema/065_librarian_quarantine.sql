-- TOOL-14's organizing half: Downloads (or any source root) organized and
-- renamed, with audited moves and batched approvals. NEVER DELETE — a file this table
-- accepts is MOVED into a quarantine root, with the path it came from recorded so the
-- move can be reversed. `core/tools/librarian.py` is the only writer, and its own
-- header explains the structural pin (`tests/test_librarian.py`) that keeps a delete
-- primitive out of that module.
--
-- One row is one proposal for one file, carrying its own decision and its own durable,
-- readable record of it: what changed (original_path -> quarantine_path), which scan
-- pass it came from (batch_id), and who decided (decided_by, decided_ms). `batch_id`
-- groups one scan so `openassist librarian decide --bulk` can accept or reject many rows in
-- one call — the "batched approvals" the slot asked for — while every row is still
-- decided, moved and reversed individually.
--
-- WHAT THIS TABLE IS NOT, READ HONESTLY. The audit rule for a vault write asks for
-- "the audit row a vault write carries": a durable, hash-chained trail through `core/security/audit.py`, tied to a
-- run and an approval. This table is its own separate, durable, readable-per-row
-- record — it satisfies that rule's SPIRIT (what changed, roughly which run, who decided)
-- — but nothing here writes into the gateway's hash-chained audit log or the
-- `approvals` table, `batch_id` is a scan grouping rather than a run/trace id, and
-- `decided_by` is a free-text string rather than a linked approval. Harmless while the
-- whole flow runs inside `./data`; it is a real gap before a run over a real
-- `~/Downloads` folder, which that rule governs.
--
-- status machine: pending -> accepted (moved) | rejected (never moved).
--                 accepted -> restored (moved back). rejected and restored are both
-- terminal; a rejected item is re-offered only by a fresh scan (a new batch_id), never
-- by flipping this row, so the original decision stays on the record exactly as made.

CREATE TABLE IF NOT EXISTS librarian_item (
  id              INTEGER PRIMARY KEY,
  batch_id        TEXT    NOT NULL,
  source_root     TEXT    NOT NULL,
  quarantine_root TEXT    NOT NULL,
  original_path   TEXT    NOT NULL,   -- absolute, as scanned
  size_bytes      INTEGER NOT NULL,
  mtime_ms        INTEGER NOT NULL,
  category        TEXT    NOT NULL,
  proposed_name   TEXT    NOT NULL,
  quarantine_path TEXT,               -- set only once actually moved (status='accepted')
  status          TEXT    NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'accepted', 'rejected', 'restored')),
  decided_ms      INTEGER,
  decided_by      TEXT,
  reason          TEXT,
  moved_ms        INTEGER,
  restored_ms     INTEGER,
  scanned_ms      INTEGER NOT NULL,
  UNIQUE (batch_id, original_path)
);

CREATE INDEX IF NOT EXISTS librarian_item_batch ON librarian_item(batch_id, status);
