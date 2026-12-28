-- A decided approval that APPROVES AN ACT (an MCP install) is spent when the act is done: `spent_at` is NULL
-- until `approval_decide.spend` stamps it, once, and a spent card approves nothing again. Cards that resume a
-- paused call are spent in the gateway's own ledger and never carry this stamp.
ALTER TABLE approvals ADD COLUMN spent_at INTEGER;
ALTER TABLE approvals ADD COLUMN spent_by TEXT;
