"""The turn's own wall time, on the wire: the badge shows it, not a span sum."""

from __future__ import annotations

import json

from tests.api.test_compat_parity import _native_turn, wired  # noqa: F401 (fixture, used by name)


def _sse_frame(body: str, name: str) -> dict:
    marker = f"event: {name}\ndata: "
    start = body.index(marker) + len(marker)
    return json.loads(body[start:body.index("\n\n", start)])


def test_the_done_frame_carries_the_turns_wall_time(wired):
    """`took_ms` on `done` is the run row's own `ended_ts - started_ts` — the receipt's number."""
    client, conn = wired
    _session, body = _native_turn(client)
    done = _sse_frame(body, "done")
    assert "took_ms" in done, "the done frame does not say how long the turn took"
    row = conn.execute(
        "SELECT started_ts, ended_ts FROM runs WHERE trace_id = ?",
        (done["trace_id"],)).fetchone()
    assert done["took_ms"] == row["ended_ts"] - row["started_ts"]


def test_a_stored_answer_carries_the_turns_wall_time(wired):
    """The stored assistant message carries the same `took_ms`."""
    client, conn = wired
    session, body = _native_turn(client)
    done = _sse_frame(body, "done")
    detail = client.get(f"/api/v1/sessions/{session['id']}").json()
    answers = [m for m in detail["messages"]
               if m["role"] == "assistant" and m["trace_id"] == done["trace_id"]]
    assert answers, "the turn's answer is not on the stored thread"
    assert "took_ms" in answers[0], "the stored message does not say how long the turn took"
    row = conn.execute(
        "SELECT started_ts, ended_ts FROM runs WHERE trace_id = ?",
        (done["trace_id"],)).fetchone()
    assert answers[0]["took_ms"] == row["ended_ts"] - row["started_ts"]


def test_a_turn_with_no_ending_yet_carries_no_wall_time(wired):
    """A message whose run never settled has no `ended_ts`."""
    client, conn = wired
    session = client.post("/api/v1/sessions", json={"title": "unsettled"}).json()
    trace_id = "turn-that-never-settled"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'auto', '', 1700000000000, 'running')", (trace_id,))
    conn.execute(
        "INSERT INTO messages (session_id, seq, role, content, created_ms, trace_id, status) "
        "VALUES (?, 1, 'assistant', '…', 1700000000001, ?, 'running')",
        (session["id"], trace_id))
    conn.commit()
    from core.sessions import thread as thread_mod
    [message] = [m for m in thread_mod.messages_of(conn, session["id"])
                 if m.trace_id == trace_id]
    assert message.to_dict().get("took_ms") is None
