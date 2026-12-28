"""The owner's card, checked against the one call that presents it.

A room that asks the console to change the head, a persona or a whole note (`POST /courier/memory`) says which card the owner tapped, and the console believes none of it
until this module has read the row itself. The card must be `approval_id`'s row for THIS trace, THIS call id and THIS tool; approved; carry a tag the console verifies
(`decision_mac.matches`, with a key the room never holds) over the arguments the call carries; and not be spent. The call must also be the one the owner approved: `matches`
recomputes the fingerprint from what is on record (their edit, else the held call) and not from the request, so the declared arguments here are held to that record.

`refusal` only reads. SPENDING IS THE CALLER'S, through `approval_decide.spend`, the one seam that stamps a card once, and before the change is made, so a crash between the two
costs a new tap and never a card that still stands over a change that was made.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from core.security import decision_mac

__all__ = ["refusal"]

#: What a decided row is read as: the columns `decision_mac.matches` binds, and the held call (`approval_previews.arguments`) it recomputes the content from.
_ROW = ("SELECT a.id, a.trace_id, a.span_id, a.ns, a.cwd, a.tool, a.decision, a.decided_at, a.decided_via, a.scope, a.decided_mac, a.amended_json, a.spent_at, "
        "p.arguments FROM approvals a LEFT JOIN approval_previews p ON p.span_id = a.span_id AND p.trace_id = a.trace_id WHERE a.id = ?")


def _id(raw: Any) -> int | None:
    """A card number as the room may say it: an integer or its decimal digits. A bool, a float, a list and any other text are not one."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, str) and raw.isascii() and raw.isdigit() and len(raw) <= 12:
        return int(raw) or None
    return None


def _held(row: sqlite3.Row) -> dict[str, Any] | None:
    """The call the owner approved, as the record has it: their edit, else the one the card showed. `None` when the record keeps neither (the tag then binds the call that arrives)."""
    for source in (row["amended_json"], row["arguments"]):
        if source:
            try:
                call = json.loads(source)
            except (TypeError, ValueError):
                return {}
            return call if isinstance(call, dict) else {}
    return None


def refusal(conn: sqlite3.Connection, approval_id: Any, *, trace_id: str, call_id: str, tool: str, arguments: Mapping[str, Any]) -> str:
    """Why `approval_id` is no card for this call, `""` when it is one that has not been spent. `arguments` are the call's declared ones, each present and `None` when the model left it out."""
    number = _id(approval_id)
    if number is None:
        return "no card was named for this change"
    row = conn.execute(_ROW, (number,)).fetchone()
    if row is None:
        return "no such card"
    if row["trace_id"] != trace_id or row["tool"] != tool or not call_id or row["span_id"] != call_id:
        return "that card is for another call"
    if row["decision"] != "approved" or not row["decided_at"] or row["decided_via"] in decision_mac.UNTAPPED:
        return "that card was not approved"
    if row["spent_at"] is not None:
        return "that card has been used"
    if not decision_mac.key() and decision_mac.required_here():
        return "this console holds no key to check a card with"
    if not decision_mac.matches(dict(row), arguments=dict(arguments)):
        return "that card's tag does not match this change"
    held = _held(row)
    if held is not None and any(held.get(name) != arguments.get(name) for name in arguments):
        return "this is not the change the card was for"
    return ""
