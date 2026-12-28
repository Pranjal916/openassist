"""Memory: one folder of markdown, kept as three distinct parts — source of truth (the folder,
owned by `adapters.store`/`adapters.folder`), a rebuildable retrieval index (`adapters.index`,
`domain.fts`, `app.retrieval`), and what one run is actually handed (`door`). Every write
goes through `adapters.safe_write` and leaves its trail in `adapters.write_audit`. Callers reach
the package through `ports`, `claimverbs` and `ownerlog` (the owner's surfaces) or `door` and `wiring` (the
loop); `domain/`, `app/` and `adapters/` are its inside. Does not own a turn's context assembly — `core.agent.context.memory` is the
loop's own meeting point with this package.
"""

__all__ = ["adapters", "app", "claimverbs", "domain", "door", "factory", "ownerlog", "ports", "wiring"]
