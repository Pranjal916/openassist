# core.clients

Outbound seams to the other two processes — credentials (`hostd`) and the room (`cell`) —
plus the door's own browser-facing client. One address, one bearer, one error taxonomy per
boundary; what either process does with a request is theirs, not this package's.

- `hostd.py` — the small, non-streaming half of talking to hostd
- `hostd_api.py` — hostd's JSON bodies and answers as pydantic models, returned by hostd's routes and read by `hostd.py`
- `cell.py` — the door's client for the room, the same seam shape as `hostd.py`
- `web.py` — the room's client for the door's courier routes: the ledger's fold, a standing task, a run's report and every change to memory

**Tests:** `tests/cell/test_cell_api.py`, `tests/security/test_admission.py`, and other tests that cross a
process boundary.

**Longer narrative:** none dedicated.
