"""What a single-client ask that raised `ModelUnavailable` owes the record, as the chain would write it.
The reason is a `chain.classify` word, never the provider's text, which can echo the request."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from core.db.events import SqliteEventSink
from core.inference.chain import classify, skip_status
from core.inference.model import ModelUnavailable
from core.security.metered import PURPOSES
from core.types import Event, new_id

__all__ = ["record"]


def record(exc: ModelUnavailable, *, client: Any, model: str | None, purpose: str, conn: sqlite3.Connection,
           trace_id: str, ns: str = "work") -> str:
    """Write `client`'s `model_skip` row like a chain member's (`chain.skip_status`) and return
    `"<slug>/<model> did not answer: <reason>"`. Never raises."""
    slug, reason = str(getattr(client, "provider", "") or ""), classify(exc.status, exc.account, by_hostd=exc.by_hostd, guard_down=exc.guard_down)[0]
    member = f"{slug}/{model}" if slug else str(model or "the model")
    try:
        event = Event(trace_id=trace_id, span_id=new_id(), kind="model_skip", provider=slug or None, model=model, ns=ns, allowed=None,
                      on_machine=getattr(client, "on_machine", None), status=skip_status(not exc.before_send),
                      input_summary=json.dumps({"model": member, "status": exc.status, "reason": reason, "unavailable_until": None}))
        SqliteEventSink(conn).emit(event)
        with conn:
            conn.execute("UPDATE events SET overhead = 1, purpose = ? WHERE span_id = ?" if PURPOSES.get(purpose, True)
                         else "UPDATE events SET purpose = ? WHERE span_id = ?", (purpose, event.span_id))
    except Exception:                                                     # noqa: BLE001
        pass
    return f"{member} did not answer: {reason}"
