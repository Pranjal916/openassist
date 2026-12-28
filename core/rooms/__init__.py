"""The rooms broker: the one process that holds the Docker socket, and the policy it applies before a
container starts. `domain/` is the RoomSpec and the refusals, `app/` the use cases, `ports.py` the engine
and the audit log, `adapters/` docker-py, sqlite and the API on the hop socket. Callers reach it through
`core.sandbox.rooms`. Strictly typed and linted (`tests/architecture/strict_packages.json`).
"""

__all__ = ["adapters", "app", "bridge", "domain", "ports"]
