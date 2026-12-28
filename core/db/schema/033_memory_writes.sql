-- The audit row CLAUDE.md gates brain edits on.
--
-- The two-way-brain amendment's condition (4) is "an audit trail per write that is durable and
-- readable after the fact: what changed, which run, which approval, and the diff retained. A
-- write nobody can reconstruct is not audited because someone said the word audited." The
-- loosening paragraph names the field list exactly: *what changed, run id, standing-grant id +
-- its content hash, artifact content hash, retained diff.*
--
-- DURABLE already existed. `core/memory/safe_write.py` appends two fsynced JSONL records per
-- write and keeps a full unified diff beside them. READABLE did not: answering "what has the
-- product changed in my brain this month" meant globbing files and parsing lines, which is the
-- same thing as not being able to answer it. This table is the readable half, and it is a
-- PROJECTION -- the JSONL stays the record of truth, exactly as it does for the gateway
-- (`core/audit.ingest`, `audit_cursor`). SQLite has one writer here; a markdown primitive that
-- wrote its own rows would be a second one, so the primitive appends and `core` folds.
--
-- ONE ROW PER WRITE, NOT PER RECORD. `safe_write` emits `intent` before it touches the file and
-- `commit` after `os.replace` returns, and the gap between them is the crash window. Collapsing
-- them onto one row keyed by `audit_id` keeps that window VISIBLE rather than averaged away:
-- `committed_ms IS NULL` means the process died mid-write, and `sha256_before` says which side
-- of the swap the file is on. A schema that could not express "we said we would and then went
-- quiet" would hide the one state a reader most needs to find.
--
-- WHY `approval_id`, `grant_id` AND `artifact_sha256` ARE NULLABLE. Not every write has each of
-- them, and a NULL that means "there was none" is more honest than a placeholder that reads
-- like one. A write with no `approval_id` is a write that never paused for a human -- that is a
-- fact about the write, and the query `WHERE approval_id IS NULL` is how someone finds them all.
CREATE TABLE IF NOT EXISTS memory_writes (
  audit_id        TEXT PRIMARY KEY,   -- safe_write's id; also names the .diff sidecar

  -- WHAT CHANGED
  ns              TEXT    NOT NULL,
  path            TEXT    NOT NULL,   -- namespace-relative, posix, matches notes.path
  created_note    INTEGER NOT NULL DEFAULT 0,
  sha256_before   TEXT    NOT NULL,   -- the literal string 'NEW_FILE' when created_note
  sha256_after    TEXT    NOT NULL,
  bytes_before    INTEGER NOT NULL,
  bytes_after     INTEGER NOT NULL,
  frontmatter_keys_changed TEXT,      -- JSON array, as the record carries it

  -- WHO AND UNDER WHAT
  trace_id        TEXT    NOT NULL,   -- the run id: joins to runs.trace_id
  actor           TEXT    NOT NULL,
  -- TEXT because `safe_write`'s parameter is `str | None` and this column must be able to hold
  -- what the JSONL actually said, not a coercion of it. SQLite applies INTEGER affinity to the
  -- TEXT side when it is compared against `approvals.id`, so the join still works; readers that
  -- want to be explicit cast.
  approval_id     TEXT,
  grant_id        TEXT,
  -- The grant's CONTENT hash, not a second copy of its id. A grant row is mutable (it can be
  -- revoked, its `decided_by` restamped), so an audit row that stored only the id would say
  -- "permitted by grant 7" and leave a reader looking at whatever grant 7 says today. The hash
  -- pins what grant 7 said at the moment of the write, and a mismatch later is a finding.
  grant_sha256    TEXT,
  -- The content hash of the artifact this write realised -- a proposal, a generated document,
  -- a transcript -- when the write came from one. Distinct from `sha256_after`, which is the
  -- note as it now stands: the same artifact can land in two notes, and a note can be edited
  -- by something that was never an artifact at all.
  artifact_sha256 TEXT,

  -- THE RETAINED DIFF
  diff_path       TEXT    NOT NULL,
  diff_sha256     TEXT    NOT NULL,   -- so a lossy read of the sidecar is detectable, not believed
  audit_path      TEXT    NOT NULL,   -- the JSONL this row was folded from

  intent_ms       INTEGER NOT NULL,
  committed_ms    INTEGER             -- NULL = the crash window; see above
);

CREATE INDEX IF NOT EXISTS idx_memory_writes_trace ON memory_writes(trace_id);
CREATE INDEX IF NOT EXISTS idx_memory_writes_note  ON memory_writes(ns, path, intent_ms DESC);
CREATE INDEX IF NOT EXISTS idx_memory_writes_time  ON memory_writes(intent_ms DESC);
-- The crash window, cheap to ask for: a partial index costs nothing when it is empty, which
-- is the state it should be in.
CREATE INDEX IF NOT EXISTS idx_memory_writes_open  ON memory_writes(intent_ms)
  WHERE committed_ms IS NULL;
