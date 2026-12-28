"""The credentials process — the credential boundary.

The only process that holds a credential. Core asks it to attach one; the credential never
crosses back. `routes/` holds its HTTP surface, one module per concern; `spend.py`, `forwards.py`,
`restart.py`, `secrets.py` and `server.py` — the ledger, the record of each forward, what a start does with both, the vault and the app itself — stay at this top level.
Does not own routing, model choice or memory — those are `core`'s, reached only through this process's own bearer.
"""

__all__ = ["forwards", "restart", "routes", "secrets", "server", "spend"]
