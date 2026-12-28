"""The bridge: the process that speaks MCP to a room's server, so that what a community server sends is parsed here and
not in the broker that holds the Docker socket. `domain/` is the engine's stream cut into lines within a byte allowance and
the control protocol, `app/` one room's session, `ports.py` the wire it runs on, `adapters/` the socket, the process
per room, the hop socket and the broker's client. Strictly typed and linted (`tests/architecture/strict_packages.json`).
"""

__all__ = ["adapters", "app", "domain", "ports"]
