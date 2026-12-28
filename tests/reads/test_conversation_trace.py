"""`core/views/reads/conversation.py`: a conversation read as turns along its head path."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.views.reads.conversation import conversation_trace
from core.security import decision_mac
from core.sessions import store as sessions_mod
from core.types import Caps, Event
from tests.doubles import fresh_db

T0 = 1_000_000


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _run(conn, session_id, trace, *, anchor=None, status="ok", model="stub-large", cost=0.5,
         latency=300, parent=None, request="the whole prompt"):
    """A finished run with one model call, linked to the conversation."""
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "q", "work", "cheap", "provider:custom", Caps(), T0, model=model,
                   raw_prompt="q")
    sink.emit(Event(trace_id=trace, span_id=f"{trace}-call", kind="model_call", ts=T0 + 1,
                    provider="custom", model=model, tier="cheap", tokens_in=40, tokens_out=9,
                    cache_read=5, cost=cost, latency_ms=latency))
    sink.finish_run(trace, status, T0 + 9, f"answer of {trace}")
    sessions_mod.link_run(conn, trace, session_id, "chat")
    with conn:
        conn.execute("UPDATE runs SET anchor_message_id = ?, parent_trace_id = ? "
                     "WHERE trace_id = ?", (anchor, parent, trace))
        conn.execute(
            "INSERT INTO call_text (trace_id, event_id, ts, system, request, response) "
            "SELECT ?, id, ts, 'the system', ?, 'the reply' FROM events WHERE trace_id = ?",
            (trace, request, trace))


def _turn(conn, session_id, asked, trace, **kw):
    q = sessions_mod.append(conn, session_id, "user", asked)
    _run(conn, session_id, trace, anchor=q.id, **kw)
    a = sessions_mod.append(conn, session_id, "assistant", f"answer of {trace}",
                            trace_id=trace, status="ok")
    return q, a


def _card(conn, trace, *, tool="Bash", requested=T0 + 100, decided=None, decision=None,
          via=None, by=None):
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, decided_by, decided_via) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (trace, f"{trace}-{tool}", "work", tool, "irreversible-needs-approval", "because",
         requested, decided, decision, by, via))
    conn.commit()
    return cur.lastrowid


def test_turns_follow_the_head_path_not_seq(conn):
    session = sessions_mod.create(conn, ns="work")
    q1, a1 = _turn(conn, session.id, "first", "t-1")
    _turn(conn, session.id, "abandoned", "t-abandoned")
    sessions_mod.set_head(conn, session.id, a1.id)
    q3 = sessions_mod.append(conn, session.id, "user", "second try")
    _run(conn, session.id, "t-3", anchor=q3.id)
    sessions_mod.append(conn, session.id, "assistant", "answer of t-3", trace_id="t-3",
                        status="ok")

    got = conversation_trace(conn, session.id)

    assert [t["asked"]["content"] for t in got["turns"]] == ["first", "second try"]
    assert [t["run"]["trace_id"] for t in got["turns"]] == ["t-1", "t-3"]
    assert [t["n"] for t in got["turns"]] == [1, 2]
    assert "t-abandoned" not in repr(got["turns"]), "the branch the owner left is absent"
    assert got["truncated"] is False
    assert got["turns"][0]["answer"]["message_id"] == a1.id
    kept = got["turns"][0]["run"]["steps"]
    assert [s["kind"] for s in kept] == ["prompt", "model_call", "answer"]
    assert not {"system", "request", "response"} & {k for s in kept for k in s}, (
        "the words kept for a call are not carried across a whole conversation")


def test_a_question_with_no_answer_joins_the_run_anchored_on_it(conn):
    session = sessions_mod.create(conn, ns="work")
    q = sessions_mod.append(conn, session.id, "user", "still going")
    _run(conn, session.id, "t-live", anchor=q.id, status="running")
    _run(conn, session.id, "t-child", anchor=q.id, parent="t-live")

    got = conversation_trace(conn, session.id)

    assert got["turns"][0]["answer"] is None
    assert got["turns"][0]["run"]["trace_id"] == "t-live", "a child run is not the turn's run"
    assert got["totals"]["states"]["running"] == 1


def test_a_resume_is_a_followup_of_its_own_trace(conn):
    session = sessions_mod.create(conn, ns="work")
    _turn(conn, session.id, "first", "t-1")
    sessions_mod.append(conn, session.id, "assistant", "resumed from a terminal",
                        trace_id="t-1", status="ok")
    q2 = sessions_mod.append(conn, session.id, "user", "second")
    _run(conn, session.id, "t-2", anchor=q2.id)
    sessions_mod.append(conn, session.id, "assistant", "answer of t-2", trace_id="t-2",
                        status="ok")
    _run(conn, session.id, "t-sub", parent="t-1")
    sessions_mod.append(conn, session.id, "assistant", "the task reported", trace_id="t-sub",
                        status="ok", kind="subagent")

    first, second = conversation_trace(conn, session.id)["turns"]

    assert first["answer"]["content"] == "answer of t-1"
    resumed, = [f for f in first["followups"] if f["kind"] is None]
    assert resumed["content"] == "resumed from a terminal" and resumed["run"] is None
    assert second["followups"][0]["kind"] == "subagent", 'a background leg lands under the turn it follows on the path'
    assert second["followups"][0]["run"]["trace_id"] == "t-sub"
    assert len(first["followups"]) == 1


def test_a_forged_card_is_unverified_and_not_a_tap(conn, monkeypatch):
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv(decision_mac.KEY_ENV, "a-test-approval-key-not-a-real-one")
    session = sessions_mod.create(conn, ns="work")
    _turn(conn, session.id, "push it", "t-1")
    _card(conn, "t-1", decided=T0 + 200, decision="approved", via="single", by="owner")

    got = conversation_trace(conn, session.id)

    card, = got["turns"][0]["cards"]
    assert card["decision"] == "approved" and card["decision_verified"] is False
    assert card["rule"] == "irreversible-needs-approval" and card["requested_at"] == T0 + 100
    totals = got["totals"]
    assert totals["taps_asked"] == 1 and totals["unverified"] == 1
    assert totals["taps_given"] == 0 and totals["owner_wait_ms"] == 0


def test_owner_wait_skips_closures_nobody_tapped(conn):
    session = sessions_mod.create(conn, ns="work")
    _turn(conn, session.id, "go", "t-1")
    _card(conn, "t-1", tool="Write", requested=1_000, decided=1_500, decision="approved",
          via="single", by="owner")
    _card(conn, "t-1", tool="Edit", requested=2_000, decided=2_250, decision="denied",
          via="bulk", by="owner")
    _card(conn, "t-1", tool="Bash", requested=3_000, decided=90_000_000, decision="expired",
          via="expired", by="system")
    _card(conn, "t-1", tool="Rm", requested=4_000)

    totals = conversation_trace(conn, session.id)["totals"]

    assert totals["taps_asked"] == 4
    assert (totals["taps_given"], totals["taps_denied"]) == (1, 1)
    assert totals["closed_untapped"] == 1 and totals["pending"] == 1
    assert totals["owner_wait_ms"] == 750, "the expired card's day is the clock's, not the owner's"


def test_totals_fall_short_of_cost_of_on_a_fork(conn):
    session = sessions_mod.create(conn, ns="work")
    q1, a1 = _turn(conn, session.id, "first", "t-1", cost=1.0)
    _turn(conn, session.id, "abandoned", "t-gone", cost=4.0)
    sessions_mod.set_head(conn, session.id, a1.id)
    q3 = sessions_mod.append(conn, session.id, "user", "again")
    _run(conn, session.id, "t-3", anchor=q3.id, cost=2.0, model="stub-small", latency=100)
    sessions_mod.append(conn, session.id, "assistant", "answer of t-3", trace_id="t-3",
                        status="ok")
    SqliteEventSink(conn).emit(Event(trace_id="t-3", span_id="skip", kind="model_skip",
                                     ts=T0 + 2, model="stub-down", status="skipped",
                                     allowed=None, latency_ms=0))

    got = conversation_trace(conn, session.id)

    totals = got["totals"]
    assert totals["cost"] == pytest.approx(3.0)
    assert got["ledger"]["cost"] == pytest.approx(7.0), "cost_of counts the branch too"
    assert totals["tokens_in"] == 80 and totals["tokens_out"] == 18
    assert totals["cache_read"] == 10 and totals["model_wait_ms"] == 400
    assert totals["members_tried"] == 3
    assert totals["turns"] == 2 and totals["states"]["answered"] == 2


def test_a_session_this_store_lacks_reads_as_none(conn):
    assert conversation_trace(conn, "no-such-session") is None


def test_a_queued_question_keeps_each_answer_on_its_own_turn(conn):
    session = sessions_mod.create(conn, ns="work")
    q1 = sessions_mod.append(conn, session.id, "user", "first")
    q2 = sessions_mod.append(conn, session.id, "user", "queued behind it")
    _run(conn, session.id, "t-1", anchor=q1.id)
    _run(conn, session.id, "t-2", anchor=q2.id)
    sessions_mod.append(conn, session.id, "assistant", "answer of t-1", trace_id="t-1",
                        status="ok")
    sessions_mod.append(conn, session.id, "assistant", "answer of t-2", trace_id="t-2",
                        status="ok")

    first, second = conversation_trace(conn, session.id)["turns"]

    assert [first["answer"]["content"], first["run"]["trace_id"]] == ["answer of t-1", "t-1"]
    assert [second["answer"]["content"], second["run"]["trace_id"]] == ["answer of t-2", "t-2"]
    assert first["followups"] == second["followups"] == []


def test_a_resume_is_not_the_answer_of_a_later_unanswered_question(conn):
    session = sessions_mod.create(conn, ns="work")
    _turn(conn, session.id, "first", "t-1")
    q2 = sessions_mod.append(conn, session.id, "user", "still going")
    _run(conn, session.id, "t-2", anchor=q2.id, status="running")
    sessions_mod.append(conn, session.id, "assistant", "resumed", trace_id="t-1", status="ok")

    first, second = conversation_trace(conn, session.id)["turns"]

    assert second["answer"] is None and second["run"]["trace_id"] == "t-2"
    assert [f["content"] for f in first["followups"]] == ["resumed"]
