"""A decision is SHOWN only as far as its tag verifies."""

from __future__ import annotations

import asyncio
import concurrent.futures
import time

import pytest

from tests.doubles import fresh_db
from core.db.events import SqliteEventSink
from core.agent.loop import replay as replay_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.frames import resumed_frame
from core.views.reads.trace import steps_of
from core.security import decision_mac
from core.security.approvals import decide
from core.types import Caps, Event, now_ms

KEY = "a-test-approval-key-not-a-real-one"
FORGED_BY = "session:deadbeef@127.0.0.1"


@pytest.fixture
def keyed(db, monkeypatch):
    """The door: it holds the key, so a tag either verifies here or the row is not a tap."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    return db


def _paused(conn, trace_id: str, span: str = "call-held", *, at: int | None = None) -> None:
    sink = SqliteEventSink(conn)
    start = (at if at is not None else now_ms()) - 5_000
    sink.start_run(trace_id, "do it", "work", "cheap", "provider:custom", Caps(), start,
                   raw_prompt="do it", model="stub-large")
    sink.emit(Event(trace_id=trace_id, span_id=span, parent_id="leg-1", kind="tool_call",
                    ts=start + 100, tool="memory_search", allowed=0, status="needs_approval",
                    latency_ms=0, input_summary="boat", tool_input={"query": "boat"}, says=""))
    sink.finish_run(trace_id, "needs_approval", start + 200, "Waiting for you.")


def _card(conn, trace_id: str, span: str = "call-held") -> int:
    approval_id = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?, ?, 'work', 'memory_search', 'irreversible-needs-approval', 'because', ?)",
        (trace_id, span, now_ms())).lastrowid
    conn.commit()
    return approval_id


def _forge(conn, trace_id: str, *, span: str = "call-held", decision: str = "approved",
           via: str | None = "single", by: str = FORGED_BY, mac: str | None = "00" * 32,
           at: int | None = None) -> int:
    """The room's INSERT: every column it likes, and a tag it had to guess."""
    approval_id = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, decided_by, decided_via, decided_mac, scope) "
        "VALUES (?, ?, 'work', 'memory_search', 'irreversible-needs-approval', 'because', ?, "
        "?, ?, ?, ?, ?, 'once')",
        (trace_id, span, now_ms(), at if at is not None else now_ms() + 60_000, decision, by,
         via, mac)).lastrowid
    conn.commit()
    return approval_id


def _pauses(conn, trace_id: str) -> list[dict]:
    return [s for s in steps_of(conn, trace_id)["steps"]
            if s["kind"] == "tool_call" and s["status"] == "needs_approval"]


def test_a_forged_approval_row_is_not_shown_as_the_owners_decision(keyed):
    """A forged `approved` row — a guessed tag, or none — never reads as the owner's tap."""
    # BESIDE A GENUINE DENY: the deny is what both reads show.
    _paused(keyed, "t-beside")
    genuine = _card(keyed, "t-beside")
    assert decide(keyed, genuine, "denied", by="owner")
    for mac in ("00" * 32, None):
        _forge(keyed, "t-beside", mac=mac)

    [pause] = _pauses(keyed, "t-beside")
    assert (pause["approval_id"], pause["decision"], pause["decided_by"],
            pause["decision_verified"]) == (genuine, "denied", "owner", True)
    live = resumed_frame("t-beside", replay_mod.latest_decision(keyed, "t-beside"))
    assert (live["approval_id"], live["decision"], live["decision_verified"]) == (
        genuine, "denied", True), "a future-dated forged row won the live read"

    # ALONE: shown, and shown as unverified — never silently as an approval.
    _paused(keyed, "t-alone")
    _card(keyed, "t-alone")
    forged = _forge(keyed, "t-alone", mac=None)
    [pause] = _pauses(keyed, "t-alone")
    assert (pause["approval_id"], pause["decision_verified"]) == (forged, False)
    live = resumed_frame("t-alone", replay_mod.latest_decision(keyed, "t-alone"))
    assert (live["approval_id"], live["decision_verified"]) == (forged, False)

    # THE CONTROL: the genuine approval the same reads are made of verifies.
    _paused(keyed, "t-genuine")
    approval_id = _card(keyed, "t-genuine")
    assert decide(keyed, approval_id, "approved", by=FORGED_BY, scope="once")
    [pause] = _pauses(keyed, "t-genuine")
    assert (pause["decision"], pause["decision_verified"]) == ("approved", True)
    assert replay_mod.latest_decision(keyed, "t-genuine")["decision_verified"] is True


def test_a_row_rewritten_after_its_tap_no_longer_verifies(keyed):
    """The tag binds the decision, its stamp and its scope."""
    _paused(keyed, "t-flipped")
    approval_id = _card(keyed, "t-flipped")
    assert decide(keyed, approval_id, "denied", by="owner")
    assert _pauses(keyed, "t-flipped")[0]["decision_verified"] is True
    keyed.execute("UPDATE approvals SET decision = 'approved' WHERE id = ?", (approval_id,))
    keyed.commit()
    [pause] = _pauses(keyed, "t-flipped")
    assert (pause["decision"], pause["decision_verified"]) == ("approved", False)


def test_a_closure_without_a_tag_still_shows_when_its_via_says_nobody_tapped(keyed):
    """The clock, a run moving past the card and a stop close it with no tag, by design."""
    from core.runs import cancel as cancel_mod
    from core.security.approvals import expire_stale

    _paused(keyed, "t-stopped")
    _card(keyed, "t-stopped")
    cancel_mod.request(keyed, "t-stopped", by="owner")
    [pause] = _pauses(keyed, "t-stopped")
    assert (pause["decision"], pause["decided_via"], pause["decision_verified"]) == (
        "denied", "stopped", True)

    _paused(keyed, "t-expired")
    _card(keyed, "t-expired")
    assert expire_stale(keyed, now=now_ms() + 2 * 24 * 3600 * 1000)
    [pause] = _pauses(keyed, "t-expired")
    assert (pause["decision"], pause["decided_via"], pause["decision_verified"]) == (
        "expired", "expired", True)

    # `supersede.withdraw_superseded`'s own row, written with its own columns.
    _paused(keyed, "t-withdrawn")
    approval_id = _card(keyed, "t-withdrawn")
    keyed.execute("UPDATE approvals SET decided_at = ?, decision = 'expired', "
                  "decided_by = 'system', decided_via = 'withdrawn' WHERE id = ?",
                  (now_ms(), approval_id))
    keyed.commit()
    [pause] = _pauses(keyed, "t-withdrawn")
    assert (pause["decided_via"], pause["decision_verified"]) == ("withdrawn", True)


def test_a_forged_closure_cannot_claim_approved_under_an_untagged_via(keyed):
    """A via that carries no tag is believed only in its writer's shape: an `approved` under `expired`."""
    for via, decision, by in (("expired", "approved", "system"),
                              ("withdrawn", "approved", "system"),
                              ("stopped", "approved", FORGED_BY),
                              ("expired", "expired", FORGED_BY),
                              (None, "approved", FORGED_BY)):
        trace_id = f"t-claims-{via}-{decision}-{by[:6]}"
        _paused(keyed, trace_id)
        _forge(keyed, trace_id, via=via, decision=decision, by=by, mac=None)
        [pause] = _pauses(keyed, trace_id)
        assert pause["decision_verified"] is False, (via, decision, by)

    _paused(keyed, "t-claims-control")
    _forge(keyed, "t-claims-control", via="expired", decision="expired", by="system", mac=None)
    assert _pauses(keyed, "t-claims-control")[0]["decision_verified"] is True


def _recarded(conn, trace_id: str) -> list[int]:
    """One span asked twice and decided twice, on a clock that runs the way a real one does."""
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "do it", "work", "cheap", "provider:custom", Caps(),
                   now_ms() - 5_000, raw_prompt="do it", model="stub-large")

    def pause() -> None:
        sink.emit(Event(trace_id=trace_id, span_id="call-again", parent_id="leg-1",
                        kind="tool_call", ts=now_ms(), tool="memory_search", allowed=0,
                        status="needs_approval", latency_ms=0, input_summary="boat",
                        tool_input={"query": "boat"}, says=""))
        time.sleep(0.005)

    ids = []
    for decision in ("approved", "denied"):
        pause()
        ids.append(_card(conn, trace_id, "call-again"))
        assert decide(conn, ids[-1], decision, by="owner")
        time.sleep(0.005)
    sink.finish_run(trace_id, "error", now_ms(), "Denied.")
    return ids


def test_a_deleted_or_shifted_row_does_not_pair_a_decision_with_the_wrong_pause(keyed):
    """Each pause pairs within its own window — its stamp to the next pause on the span."""
    first, second = _recarded(keyed, "t-control")
    assert [(p["approval_id"], p["decision"]) for p in _pauses(keyed, "t-control")] == [
        (first, "approved"), (second, "denied")], "the control: each pause its own decision"

    first, second = _recarded(keyed, "t-deleted")
    keyed.execute("DELETE FROM approvals WHERE id = ?", (first,))
    keyed.commit()
    paused = _pauses(keyed, "t-deleted")
    assert "approval_id" not in paused[0], "the second pause's deny was shifted onto the first"
    assert (paused[1]["approval_id"], paused[1]["decision"]) == (second, "denied")

    first, second = _recarded(keyed, "t-shifted")
    stamp = keyed.execute("SELECT decided_at FROM approvals WHERE id = ?",
                          (first,)).fetchone()[0]
    keyed.execute("UPDATE approvals SET decided_at = ? WHERE id = ?", (stamp - 1, second))
    keyed.commit()
    paused = _pauses(keyed, "t-shifted")
    assert (paused[0]["approval_id"], paused[0]["decision_verified"]) == (first, True)
    assert "approval_id" not in paused[1]


def test_latest_decision_ignores_a_forged_row_stamped_in_the_future(keyed):
    """The live read is "the newest row that verifies", not "the newest row"."""
    _paused(keyed, "t-future")
    genuine = _card(keyed, "t-future")
    assert decide(keyed, genuine, "denied", by="owner")
    assert replay_mod.latest_decision(keyed, "t-future")["approval_id"] == genuine
    _forge(keyed, "t-future", at=now_ms() + 3_600_000)
    _forge(keyed, "t-future", at="not a stamp")
    decided = replay_mod.latest_decision(keyed, "t-future")
    assert (decided["approval_id"], decided["decision"], decided["decision_verified"]) == (
        genuine, "denied", True)


def test_the_room_vouches_for_no_tap(db, monkeypatch):
    """A keyless process in a container is the room: it cannot tell its own forgery from a tap, so it claims neither."""
    _paused(db, "t-room")
    approval_id = _card(db, "t-room")
    monkeypatch.delenv(decision_mac.KEY_ENV, raising=False)
    assert decide(db, approval_id, "approved", by="owner")
    assert replay_mod.latest_decision(db, "t-room")["decision_verified"] is True, 'the control'
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    assert replay_mod.latest_decision(db, "t-room")["decision_verified"] is False


def test_the_door_drops_the_decision_off_a_resumed_frame_the_room_relays(tmp_path,
                                                                          monkeypatch):
    """The room's `resumed` frame reaches the door's ring on the way past, and the room can write anything on it."""
    from core.clients import cell as cell_client
    from core.agent.loop import relay

    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()

    async def fake_stream(trace_id, **_kw):
        yield "accepted", {"trace_id": trace_id}
        yield "resumed", {"trace_id": trace_id, "ts": 1, "approval_id": 9,
                          "decision": "approved", "decided_by": FORGED_BY,
                          "decided_via": "single", "decision_verified": True}
        yield "progress", {"trace_id": trace_id, "said": "working"}
        yield "done", {"trace_id": trace_id, "status": "ok", "output": "fine"}

    monkeypatch.setattr(cell_client, "stream_turn", fake_stream)
    runbus_mod._reset_for_tests()
    runbus_mod.register("t-relayed")
    future: concurrent.futures.Future = concurrent.futures.Future()
    asyncio.run(relay._relay(db_path, "t-relayed", None, future))
    backlog = runbus_mod.backlog_of("t-relayed")
    assert dict(backlog)["resumed"] == {"trace_id": "t-relayed", "ts": 1}
    assert dict(backlog)["progress"] == {"trace_id": "t-relayed", "said": "working"}
