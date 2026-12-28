"""Compaction: one engine that keeps a conversation inside a model's window, called by the loop and by `/compact`. `domain/` is the numbers
(functions of the window), the two rungs (clear old tool output; summarise with the real history), the anchor index and the record; `ports.py`
is the summariser and the prefix; `app/` is the one entry point; `adapters/` asks the run's model and files the pass. The LLD is
`docs/specs/compaction-v2.md`. Strictly typed and linted (`tests/architecture/strict_packages.json`).
"""

__all__ = ["adapters", "app", "domain", "ports"]
