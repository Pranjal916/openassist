-- Which synced connector files a run opened with `memory_read`.
--
-- Written by the reader itself (`core/memory/tools._read`) at the moment it resolves a path to a
-- file under `sources/`, keyed by the run's trace and the CANONICAL folder-relative path it
-- opened. `core/memory/lineage.of_run` reads it to know a run took in outside text; it does not
-- re-derive that from `tool_inputs`, which is a redacted, key-sorted, length-capped copy of the
-- arguments and not the file that was read.

CREATE TABLE IF NOT EXISTS memory_source_reads (
    trace_id TEXT NOT NULL,
    path     TEXT NOT NULL,
    PRIMARY KEY (trace_id, path)
);
