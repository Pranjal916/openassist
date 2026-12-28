-- What kinds of untrusted content a run has read, as the sentinel told core on its answers.
--
-- Two flags per run, 1 once the sentinel's per-run posture (`posture` on its `/authorize` and
-- `/execute` answers) said the run read the memory folder (`memory`) or anything else its taint
-- rule counts (`internet`). MONOTONIC: written only as `flag | new`, so once 1 it stays 1 for the
-- life of the trace, long after the sentinel's own copy has expired with the run's grant window.
-- 0 means the sentinel never said so, not that the run read nothing: an older sentinel sends no
-- posture. Read back by `core/reads/trace.steps_of` as `posture.memory_and_web`. Visible, not
-- enforced: nothing here holds a call. `posture_memory` is also raised when a turn is handed the
-- per-turn memory block (`core/loop/run._stamp_provenance`), which the sentinel never sees.

ALTER TABLE runs ADD COLUMN posture_memory   INTEGER NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN posture_internet INTEGER NOT NULL DEFAULT 0;

-- Which doubtful claims a run's memory reads SELECTED, recorded by the reader before it cuts or
-- renders anything: `memory_read` and `memory_search` cap what the model sees in the middle of a
-- line, and a claim's `[outside]` or `[tainted-derived]` tag sits at its end, so the rendered
-- output is not a safe place to read a label from. One row per (run, label); read back by
-- `core/memory/lineage.of_run`, which answers `tainted-derived` for a run that has one.

CREATE TABLE IF NOT EXISTS memory_doubtful_reads (
    trace_id TEXT NOT NULL,
    label    TEXT NOT NULL,
    PRIMARY KEY (trace_id, label)
);
