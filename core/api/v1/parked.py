"""`GET /parked`: what the night parked for the owner and what it refused, read from the sentinel's files and ledger (`core/views/reads/parked.py`).

Behind the owner's bearer like every read: the agent holds none (`tests/api/test_the_agents_hop_writes_nothing.py`), and the files it describes are the
sentinel's, which the agent cannot reach. The tap itself is the ordinary decide route (`POST /approvals/{id}/decide`), which takes the park branch for
a card an open park is for.
"""

from __future__ import annotations

import contextlib

from fastapi import Query, Request

from core.api.v1._base import _conn, router
from core.views.reads import parked as parked_mod
from core.security import gateway_client, parks as parks_mod

#: How long a read of the night waits for the sentinel to close a park the owner denied: a read must not hang on a sentinel that is down.
CLOSE_WAIT_S = 1.5


@router.get("/parked")
def parked(request: Request, since: int | None = Query(None, ge=0)) -> dict:
    """The open cards (`cards`, each naming its `task` so a reader groups them), the recently decided (`recent`), and what the night refused (`refused`:
    `bounds`, `private`, `other` and the newest few by name). `since` (unix ms) moves the refusals' window from its default of a day. `readable` is
    false, with `says`, when the sentinel's folder could not be listed."""
    with contextlib.closing(_conn(request)) as conn:
        # A park the owner denied while the sentinel was down is still open there. Its close is asked again here, so the card goes when the sentinel is back
        # and not when some later run happens to end (`parks.sync` does the same at a fold). It is only the close the owner already asked for.
        parks_mod.retry_denied_closes(conn, close=lambda park_id, reason: gateway_client.close_park(park_id, reason, timeout_s=CLOSE_WAIT_S))
        return parked_mod.parked_read(conn, since_ms=since)
