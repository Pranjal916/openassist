# core.memory

Memory: one folder of markdown (the source of truth), a rebuildable SQLite index over it, and what one
turn is handed. The design, the rules and the caps are on [5 · Memory](../../docs/specs/5-memory.md);
each module's docstring says its job.

Rules for an editor:

- Callers outside the package reach it through `ports.py` (the owner's surfaces; `factory.service(conn)`
  is the one constructor) or `door.py` (the loop, built by `wiring.py`). `domain/`, `app/` and `adapters/`
  are inside, layered by `pyproject.toml`.
- `adapters/safe_write.py` is the only way the product writes a note; `adapters/clock.py` is the owner's
  day that every read and write agrees on.
- `domain/`, `ports.py`, `door.py` and `ownerlog.py` are strictly typed (`tests/architecture/strict_packages.json`).

Tests: `tests/memory/`; the fastpath is `tests/context/test_memory_fastpath.py`.
