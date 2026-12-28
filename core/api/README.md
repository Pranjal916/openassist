# core.api

The console (`web`) — trusted, in `docs/security.md`'s three zones: the FastAPI app,
its bind policy and sign-in shell (`door.py`), and the versioned HTTP surface, one module
per domain (`v1/`). The only process that publishes a port the owner's browser reaches.

- `door.py` — the app, bind policy, sign-in shell
- `v1/` — the versioned route handlers, one module per domain: `_base`, `account`,
  `approvals`, `chat`, `compact`, `connect`, `ledger`, `models`, `notes`, `openai_compat`,
  `ops`, `owner`, `providers`, `roomdoor`, `roomdoor_memory`, `runs`, `session_trace`

**Tests:** `tests/api/test_api.py`, `tests/api/test_api_contract.py` (the openapi walk: auth and error shape on every route), plus most route-specific tests
(`test_approval_*.py`, `test_connect_*.py`, `test_account.py`, …).

**Longer narrative:** `docs/specs/6-interface.md`
