"""Spaces: a data package that arranges the owner's plugins for one part of their life, and runs no code.
`domain/` is the closed `io.openassist/space.json` parse, `ports.py` the store, `app/` the API answers,
`adapters/` `openassist.db`. Strictly typed and linted (`tests/architecture/strict_packages.json`)."""

__all__ = ["adapters", "app", "domain", "ports"]
