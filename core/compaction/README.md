# core/compaction

One engine keeps a conversation inside the model's window: a stale clear below the trigger, rung 1
(old tool results become stubs `recall_output` reads back) and rung 2 (a checkpoint summary), plus the
inline cap on a tool's result. `app/engine.py`'s `run(request, summariser, prefix)` is the only entry
point; every number is a function of the window in `domain/numbers.py`.

Rules that bind an edit:
- The engine writes nothing; the loop files the snapshot and the record.
- Nothing the agent writes raises trust: a summary has `origin.source = "summary"` and no receipt
  unless the sentinel vouches (`core.security.provenance`). Owner rows keep their receipts.
- A summary request repeats the last call's model, thinking and tools, so the provider's cache holds.

Design, numbers and the file map: `docs/specs/compaction-v2.md`. Tests: `tests/compaction/`.
