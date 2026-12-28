# core.config

The hand-turned levers: the routing dial, the role resolver, and compaction's thresholds. A
model client, a run or anything that spends reads a lever here — none of them is one.

- `routing.py` — the routing file as data: caps, model roles, memory keys
- `roles.py` — who answers for a role, one resolver so four levers cannot mean four things
- `compaction.py` — `CHARS_PER_TOKEN`, the estimator's rate, which packages that may not import each other all read
- `wire.py` — the numbers the agent and hostd must read the same (the longest first-word wait: `FIRST_WORD_WAIT_CEILING_S`)
- `fence.py` — the fence outside words travel in (a tag marked per session, the escape, the wrap, datamarking), spelled once for the renderer, the thread's replay and a task's report

**Tests:** `tests/config/test_dial.py`, `tests/tools/test_role_levers.py`, `tests/inference/test_role_levers_route.py`, `tests/agent/test_fence_mark.py`, `tests/inference/test_sdk.py` (the wait ceiling), `tests/hostd/test_forward_wait.py`.

**Longer narrative:** none dedicated.
