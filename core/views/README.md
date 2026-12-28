# core/views

Read models: what the routes and the screens show. Nothing here opens a write transaction.

- `reads/`: one module per read subject (runs, schedule, trace, usage, the waiting cards, …).
- `surfaces/`: the screens' read models (`activity/`, `live.py`) and the app shell (`ui.py`).
- `eval/`: the cost ledger behind `GET /api/v1/ledger`.

`core/api` routes hold no SQL: a read is a function here, a write is a function on the owning
package. `tests/architecture/test_package_surface.py` holds `route_sql` at zero.
