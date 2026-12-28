"""The audit fold files the cards for the open parks and leaves the sentinel's flag on the event
("The card follows the file").
"""

from __future__ import annotations

# ruff: noqa: F403, F405
from tests.security.parks_world import *
from tests.security.attacks import attack

@attack("rt-59")
def test_nothing_performs_at_boot(world, monkeypatch):
    """The console starting with an approved card and an open park runs nothing: no mint, no push, no call into a room."""
    park = world.park()
    decided_then_the_console_died(world, park)
    world.spent = False
    with TestClient(create_app(world.db_path)) as booted:
        booted.headers.update({"Authorization": f"Bearer {TOKEN}"})
        assert booted.get("/api/v1/approvals").status_code == 200
        audit_mod.ingest(world.conn)
    assert world.minted == [] and world.calls("push") == []


def test_a_parked_audit_line_leaves_the_event_parked(world):
    SqliteEventSink(world.conn).emit(__import__("core.types", fromlist=["Event"]).Event(
        trace_id=TRACE, span_id=SPAN, kind="tool_call", tool=TOOL, ns=NS, allowed=0, status="parked"))
    audit_mod._apply(world.conn, {"decision": "need_approval", "span_id": SPAN, "trace_id": TRACE, "parked": True, "tool": TOOL, "ns": NS,
                                  "rule": "irreversible-needs-approval", "reason": "x", "ts_ms": now_ms(), "input_sha256": "s"}, {"unmatched": 0, "approvals": 0})
    assert world.conn.execute("SELECT status FROM events WHERE span_id = ?", (SPAN,)).fetchone()["status"] == "parked"


def test_the_fold_gives_an_open_park_its_card_once(world):
    """`audit.ingest` is where the card is filed (the sentinel's line for the pause folds in there, and a park whose line was never folded still has its file): every fold leaves each open park with exactly one pending card, from the file."""
    park = world.park()
    assert world.pending() == []
    audit_mod.ingest(world.conn)
    (card,) = world.pending()
    assert (card["trace_id"], card["span_id"], card["input_sha256"]) == (park.trace_id, park.span_id, park.input_sha256)
    audit_mod.ingest(world.conn)
    assert len(world.pending()) == 1

