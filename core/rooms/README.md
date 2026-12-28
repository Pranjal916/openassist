# core.rooms

The rooms broker (`rooms` in compose): the one process that holds the Docker socket. A caller asks for a room (a `RoomSpec`,
`core/workload/spec.py`) on a sentinel ticket; the broker checks its policy, re-reads the plugin store, re-checks every folder,
asks hostd for the secrets, starts the room behind its own smokescreen proxy, hands its stdio to `core.bridge`, and witnesses
its egress. `adapters/engine.py` is the only module that calls docker-py. Strictly typed (`strict_packages.json`).

The rules and their tests: [docs/specs/plugins.md](../../docs/specs/plugins.md) ("The sealed room", "The LAN
exception", "Rules by package"). Tests: `tests/rooms/`, `tests/deploy/test_rooms_service.py`.

A plugin whose starts keep failing rests (`app/rests.py`): three consecutive failures from hostd's handover to the session opening rest it for 5
minutes, doubling to 60, and a start in that time is refused with the time. The rest is lifted only by the console's own route
(`DELETE /v1/plugins/{plugin}/rest`, console-only in `domain/grants.py`); the agent's room stop never touches it.
