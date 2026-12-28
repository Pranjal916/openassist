# core.cell

The agent (`cell`) — the mind, in `docs/security.md`'s three zones: the process that
does the doing, with no route off the machine and no standing bearer of its own. A FastAPI
app; the clock moved to the console, and a scheduled occurrence reaches this process the
same way a turn does, pushed to `/job` under a capability the console mints. No shell runs
in it any more (`bash` executes in `core.runner` instead, over a socket), and it publishes
no port the owner's browser reaches.

- `app.py` — `openassist cell`, the agent's own entrypoint
- `api.py` — start a turn or a scheduled occurrence here, watch its frames come back, and read one tool of one plugin for a space's watch rule (`/read`, which answers when it is done)

**Tests:** `tests/cell/test_cell.py`, `tests/cell/test_cell_api.py`, `tests/tools/test_watchread.py`, `tests/repo/test_one_turn_one_home.py`,
`tests/loop/test_turn_in_the_room.py`.

**Longer narrative:** none dedicated; the five-service split is described in `docs/security.md`.
