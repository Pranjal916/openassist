"""The file index: what a space that reads folders knows of them. `domain/` says what a file is, what is never indexed and how the Files plugin's answers are read; `ports.py` is what
the index needs of the plugin and of its own store; `app/` is the bounded step the scheduler takes, what the page shows and the search; `adapters/` keeps the index in its own
SQLite file and reaches the plugin's read tools. Derived and rebuildable, never the source of truth. Strictly typed and linted (`tests/architecture/strict_packages.json`).
"""

__all__ = ["adapters", "app", "domain", "ports"]
