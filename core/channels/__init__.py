"""Channels: the owner talks to the assistant from a chat app, in the same sessions as the browser. `ports.py` is the contract one
adapter per platform implements; `domain/` the shapes and the one owner check (`authority`), the session key, the fence-aware split and
the stream pace; `registry` the platforms this build ships, one row each; `app/` the intake every adapter delivers to, delivery and the stream by edit; `adapters/` the platforms; `service` the process that runs them. The design is
`docs/specs/channels.md`. Strictly typed and linted (`tests/architecture/strict_packages.json`).
"""

__all__ = ["adapters", "app", "domain", "ports", "registry", "service"]
