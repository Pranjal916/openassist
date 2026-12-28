# core.eval

What ran and what it cost — the read the product makes of its own history.

- `ledger.py` — what ran in a window, what it cost, where the tokens went, per model;
  backs `GET /api/v1/ledger`. Reads the `events` and `runs` tables and never writes to them.
- `recall_probes.json` + `recall_baseline.json` — the queries the recall suite asks of the synthetic memory
  folder in `tests/fixtures/recall/` and the floor its scores are held to. Data only; the suite reads them.

- `memory_bench_baseline.json` — the floors the memory recall bench (`tools/bench/memory_bench.py`, fixture `tests/fixtures/memory-bench/`) holds each
  retrieval arm to: each arm's first measurement (keyword, hybrid, push; the chat classes `said` and `preference` from their own first measurement), rounded down, never tuned up. Data only; `tests/memory/test_memory_bench.py` reads it.

**Tests:** `tests/eval/test_ledger.py`, `tests/memory/test_recall_suite.py`, `tests/memory/test_memory_bench.py`.
