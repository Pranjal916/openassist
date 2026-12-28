"""The Overview's `live` revision: what the bus knows that no stored row does.

A run's last frame, and the tool call it is in, are memory (`core.agent.loop.runbus.live_topics`), never an `events` row: a call's span is written when it ENDS, so the
`events` and `runs` revisions do not move when a model call begins or a tool call starts. The Overview refetches on this one, so a dot waiting at the Sentinel
appears when the call begins and not when it lands.

The string is a hash of `(trace, last, tool_span)` for each run still going, so it moves when a run starts or ends, when its newest frame changes kind
(`routed`, `delta`, `waiting`, `span`, `tool_started`, `tool_settled`) and when the tool call it is in changes, and it does NOT move on each `delta` of one answer's text. Opaque
like every revision: nothing may parse it. Registered with the contributed revisions (`core.views.reads.contributed`), so a reader that fails costs this key and no other.
"""

from __future__ import annotations

import hashlib
import sqlite3

from core.views.reads import contributed

__all__ = ["live_revision"]

#: Hex characters of the digest kept: the string only has to differ from the last one, and travels in every `rev` frame.
_DIGEST_HEX = 12


@contributed.revision("live")
def live_revision(_conn: sqlite3.Connection) -> str:
    # Imported here: `core.agent.loop` sits below this package, and the bus pulls in the loop's whole import graph.
    from core.agent.loop import runbus

    seen = sorted((str(topic["trace_id"]), str(topic["last"]), str(topic["tool_span"])) for topic in runbus.live_topics())
    return hashlib.blake2b(repr(seen).encode(), digest_size=_DIGEST_HEX // 2).hexdigest()
