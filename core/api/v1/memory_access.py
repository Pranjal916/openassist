"""The memory access log over HTTP: what each turn was handed from memory and what it asked of it.

Read-only. A row is one call through the memory door: the `run`, the model's tool-call id (`call`,
empty for the digest), the `tool` and the `posture` the sentinel gave it. A posture is never null
once the sentinel has answered; `null` is an answer that was malformed or carried none: unknown, not
clean. The log keeps no text, so a read or a write names its `path`, and a digest or a search lists
the notes it handed over in `paths`. A call the door did not carry out has an `outcome`: `held` (a
write waiting for the owner) or `refused`. The door writes the rows; the owner's service reads them.
"""

from __future__ import annotations

import contextlib

from fastapi import Query, Request

from core.api.v1._base import _conn, router
from core.memory.ownerlog import Access
from core.memory.factory import service as memory_service

#: The most rows a page holds.
PAGE_MAX = 200


def _row(a: Access) -> dict:
    row: dict = {"at": a.at, "run": a.run, "call": a.call, "tool": a.tool,
                 "posture": ({"memory": "memory" in a.posture, "internet": "internet" in a.posture}
                             if a.posture else None),
                 "namespace": a.namespace, "bytes": a.nbytes}
    if a.kind in ("held", "refused"):
        row["outcome"] = a.kind
    if a.path:
        row["path"] = a.path
    if a.paths:
        row["paths"] = list(a.paths)
    return row


@router.get("/memory/access")
def memory_access(request: Request, run: str = Query(""), tool: str = Query(""),
                  since: int = Query(0, ge=0), cursor: int = Query(0, ge=0),
                  limit: int = Query(50, ge=1, le=PAGE_MAX)) -> dict:
    """`{rows, next}`: the log newest first. `run` and `tool` keep one run's or one tool's rows,
    `since` is epoch ms (a row at that moment counts), and `limit` at most 200. `next` is the
    `cursor` of the following page, null on the last."""
    with contextlib.closing(_conn(request)) as conn:
        page = memory_service(conn).access_log(run=run, tool=tool, since=since,
                                                       before=cursor, limit=limit + 1)
    more = len(page) > limit
    return {"rows": [_row(a) for a in page[:limit]], "next": page[limit - 1].id if more else None}
