"""The route a cloud-grant tap was made about, as one digest, and whether the run still agrees.

A gate approval has no call arguments, so its tag used to say nothing about where the run
goes. `route_sha256` fingerprints what the run recorded before it paused (its namespace, tier
and route JSON), the console signs it in `approval_decide.decide`, and `decision_mac` and
`replay.plan_resume` verify it where the key is held. `runs.adapter` and `runs.model` are left
out on purpose: `chain.stamp_answering` rewrites them after a leg answers, and the route JSON
already carries adapter, model, chain and local_only. `route_drift` is the separate question
of whether those two columns still agree with the route.

Pure reads, no limit and no config value. Imports the stdlib and `ROUTE_GATE_SPAN` only.
"""

from __future__ import annotations

import json
import sqlite3

from core.security.audit import ROUTE_GATE_SPAN
from core.util.fingerprint import sha256_hex

__all__ = ["ROUTE_GATE_SPAN", "route_sha256", "route_drift"]


def _recorded(conn: sqlite3.Connection, trace_id: str):
    return conn.execute("SELECT ns, tier, route, adapter, model FROM runs WHERE trace_id = ?",
                        (trace_id,)).fetchone()


def _route_of(text) -> object:
    """The route as JSON where it parses, else the raw text, else ''."""
    if not text:
        return ""
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return str(text)


def route_sha256(conn: sqlite3.Connection, trace_id: str) -> str:
    """sha256 of the run's recorded ns, tier and route, or '' when the trace has no run row."""
    row = _recorded(conn, trace_id)
    if row is None:
        return ""
    body = json.dumps({"ns": row["ns"], "tier": row["tier"], "route": _route_of(row["route"])},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_hex("route-v1|" + body)


def route_drift(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """A sentence naming the two measured pairs when the run's adapter and model columns do not
    agree with its recorded route (or the route names no adapter), else None."""
    row = _recorded(conn, trace_id)
    if row is None:
        return None
    route = _route_of(row["route"])
    route = route if isinstance(route, dict) else {}
    have = (row["adapter"] or None, row["model"] or None)
    want = (route.get("adapter") or None, route.get("model") or None)
    if want[0] is not None and have == want:
        return None
    return (f"the run's adapter and model columns are {have[0]!r} and {have[1]!r}, but the "
            f"route it recorded names {want[0]!r} and {want[1]!r}, so it is not resumed on "
            f"either — stop the run and ask again")
