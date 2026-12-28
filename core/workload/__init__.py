"""The vocabulary a plugin's spec and a room share, imported by `core.plugins`, `core.rooms` and hostd and importing none of them
(`pyproject.toml`): the RoomSpec a caller sends (`spec`, with the workload name, the secret and variable names and the policy's `Refused`),
what a room may reach (`egress`, `lan`), how its secrets are laid out (`layout`) and which variables the gate owns (`trust`), a folder
slot's grammar (`slots`), the URL a package is fetched from (`fetch`), the one canonical hash of a value (`canonical`), the tools pin
(`toolspin`), a server's own words cleaned for a card (`describe`) and the invisible characters taken out of them (`invisible`). Strictly
typed and linted (`tests/architecture/strict_packages.json`).
"""

__all__ = ["canonical", "catalog", "describe", "egress", "fetch", "invisible", "lan", "layout", "slots", "spec", "toolspin", "trust"]
