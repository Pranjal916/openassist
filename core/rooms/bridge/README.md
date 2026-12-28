# core.bridge

The bridge (`bridge` in compose) speaks MCP to a room's server, so a community server's bytes are parsed here and not in the
broker that holds the Docker socket. The broker attaches the room's stdio and passes the descriptor over the hop socket
(`socket.send_fds`): a hijacked stream can make no engine call. A descriptor cannot cross a machine, so the bridge lives on the
engine's host. The service has its own uid, `network_mode: none`, no port, no bearer, no socket but its own, 512m, 0.5 CPU,
128 pids (`tests/deploy/test_bridge_service.py`). Strictly typed and linted (`tests/architecture/strict_packages.json`).

- `domain/frames.py` - the attach stream as whole stdout lines within a byte allowance. Every byte read counts; a line over its
  ceiling is dropped unparsed; a header the engine does not write is `Torn`. A flood is cut at the cap before anything is parsed.
- `domain/protocol.py` - the closed broker protocol (`ping`, `open` with a descriptor, `call`), one JSON line each way; the
  deadline and byte ceilings (a request asks for less, never more; the 1 MiB cap fits the child's memory ceiling); `MAX_ROOMS`,
  with the parent plus every room at its ceiling inside `mem_limit`.
- `app/session.py` - `RoomSession`: the SDK's `ClientSession`, `initialize`, every page of `tools/list` (pinned through
  `core.workload.toolspin`) and `tools/call`, each under a deadline. A flood, a deadline, a vanished server, the memory ceiling
  or a torn frame ends the session (`Ended`); a server error (`Declined`) or a non-JSON-RPC line (dropped) does not. Between
  calls a server may say `IDLE_BYTES`, one line at most `IDLE_LINE_BYTES`.
- `adapters/stream.py` - the socket as the SDK's transport, with no buffer between; nothing a server wrote reaches a log or error.
- `adapters/child.py` - one room's process, at most `CHILD_MEMORY_BYTES` more than it was forked with; exits when the session
  ends or the broker hangs up, dropping a call in flight so a stop frees the slot at once.
- `adapters/serve.py` - `openassist bridge`: admits the hop table's uid before reading a byte, forks a child per connection;
  no thread, no event loop, parses nothing.
- `adapters/client.py` - the broker's end: `Bridge().open(room, fd, deadline_s=...)` returns a `Room` with pinned `tools` and `pin`.

**Traps.** The caller closes its copy of the descriptor once `open` returns, or the stream outlives the session. Dropping a
`Room` ends its session, and whoever holds the room stops it then: Docker only closes stdin. The bridge never launches a
server and reads no launch field.

**Tests:** `tests/bridge/`, `tests/plugins/test_tools_pin.py` (the golden vector), `tests/deploy/test_bridge_service.py`.
