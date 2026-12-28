# core.subagents

Background tasks a turn starts: their own runs, with a parent link. Does not run the parent
turn — a sibling of `core.loop`, which starts these and reads them back.

- `tasks.py` — a subagent's whole lifecycle: spawn, slots, depth, delivery
- `spawn.py` — the `spawn` tool, offered to a foreground chat turn and nothing else
- `heavy.py` — the `heavy` tool (owner's `/heavy`): one question to three read-only helpers on fixed angles, written as one group; helpers never ask (`heavy-read`), the group has its own cap, the parent judges
- `reader.py` — the reader fork: reads a plugin's output holding no privilege; its report is fenced data; it reads ONE plugin, the one it was spawned for, and is offered only that plugin's declared read tools
- `route.py` — which model a background task answers on: the chat's pick when the owner made one (a reader only a local pick), else the role lever's chain
- `escalate.py` / `retry.py` — the one re-run a stuck `light` task earns
- `follower.py` / `delivery.py` — following a subagent's trace and delivering its leg
- `join.py` — the `join` tool's wait for a turn's tasks, and what a resumed turn is told of the tasks that ended while it waited on the owner
- `followup.py` — how a parent hears its tasks ended: at its next step while it runs, and in one follow-up turn once the last report is in the thread; a follow-up starts no task
- `slots.py` — the room-wide gate on how many subagents run at once
- `legs.py` — a leg's hold on the slots' narrowing, and its one-line status
- `sources.py` — the pages a background task actually fetched
- `_shared.py` — constants and `SpawnRefused`, shared by the split of `tasks.py`

**Tests:** `tests/subagents/test_subagents.py` (the follow-up's claim and report order too) and the `test_subagent_*.py` family (`spawn`, `tree`,
`escalate`, `escalation`, `depth_lockstep`, `gateway`, `sources`, `docs`); `test_heavy.py` and `gateway/internal/policy/heavy_test.go` for Heavy.

**Longer narrative:** `docs/specs/4-loop.md`, "Background tasks".
