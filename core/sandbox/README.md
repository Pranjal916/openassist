# core.sandbox

Where the agent's `bash` runs. One declaration, drivers behind it; `core.agent` reaches the
runner's client only through here (an import-linter contract in `pyproject.toml`).

- `contract.py` - `Sandbox` (Protocol: `run`, `boot_id`), `SandboxResult` (carries `isolated`),
  and the closed `BoxKind` a scheduled job's `box` may name
- `compose.py` - the driver today: the runner's unix socket. It claims no isolation, so every
  result says `isolated=False`, and that value rides into the trace (`tool_outputs.isolated`,
  the `span` frame's `isolated`)
- `rooms.py` - `RoomsBroker`, the client of the rooms broker (`core.rooms`) on its hop socket: `open(RoomSpec)` (the room, the boot id a
  call's ticket is bound to and the tools hostd named; `start` is its room alone), `call` (a plugin's call, on the sentinel's ticket for
  it), `state`, `stop`, `live`. The broker's policy is the broker's; a refusal comes back as a `RoomsError` carrying its code. It is
  not a `Sandbox` driver: `bash` never goes to a room
- `host.py` - the dev-only host lane: opt-in (`OPENASSIST_SANDBOX_DRIVER=host`, refused inside a container). Runs the
  command here with the runner's named environment, claims no isolation and carries no ticket
- `registry.py` - `OPENASSIST_SANDBOX_DRIVER` = `compose` | `host`; unset is `compose`, anything else refuses, naming the key. The driver
  picks the lane: `compose` is the runner socket (none set: `runner_unavailable`), `host` is the only way to the host and an unset or unknown
  value never gets there. Every process that runs the loop (`run`, `resume`, `serve`, `cell`) validates the setting at start and the value
  is read on every call, so a restart applies a change; the ceiling `OPENASSIST_BASH_SECONDS` is clamped to `max_bash_seconds`

**Tests:** `tests/sandbox/`, with `tests/sandbox/fake.py` the scripted double.
