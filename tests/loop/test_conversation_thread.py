"""A conversation must keep its thread across an approval pause."""

from __future__ import annotations


import pytest
from fastapi.testclient import TestClient

from core.sessions import store as sessions_mod
from core.api import create_app
from core.types import now_ms
from tests.doubles import fresh_db, shown

TOKEN = "thread-test-token"
CLI_SESSION = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def _paused_cloud_turn(conn, *, session_id: str, trace_id: str = "trace-paused"):
    """The shape: a chat turn that paused on the cloud-ask-needs-grant pause before any CLI ran."""
    from core.security.audit import ROUTE_GATE_SPAN

    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "conversation_id, source) VALUES (?,?,?,?,?,?,?,?,?)",
        (trace_id, "what do you think Pepper has to do?", "health", "hard", "claude_code",
         now_ms() - 9000, "needs_approval", session_id, "chat"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, ROUTE_GATE_SPAN, "health", "cloud", "cloud-ask-needs-grant",
         "answering in health at cloud quality needs a grant", now_ms() - 8000,
         "health/hard"))
    conn.commit()
    return int(cur.lastrowid)


def test_granting_the_cloud_ask_carries_the_cli_session_onto_the_conversation(wired, monkeypatch):
    """The defect, at the endpoint that has it."""
    client, conn = wired
    created = client.post("/api/v1/sessions", json={"title": "Pepper"})
    assert created.status_code in (200, 201), created.text
    session_id = created.json()["id"]
    approval_id = _paused_cloud_turn(conn, session_id=session_id)

    from core.agent.loop import run as run_mod

    async def fake_resume(conn_, trace_id, **_kwargs):
        """Stand in for the real resumed leg, doing the one thing it really did here:
        write the session id onto the run row on its way out."""
        with conn_:
            conn_.execute("UPDATE runs SET session_id = ?, status = 'ok' WHERE trace_id = ?",
                          (CLI_SESSION, trace_id))
        return run_mod.RunOutcome(trace_id, "ok", "Here is what your records hold on Pepper.")

    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)

    decided = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True})
    assert decided.status_code == 200, decided.text
    assert decided.json()["resumed"] is True

    found = sessions_mod.get(conn, session_id)
    assert found.cli_session_id == CLI_SESSION, (
        "the conversation did not learn the CLI session id the resumed leg created, so the "
        "next turn will run with no --resume and answer as if this conversation never "
        "happened")


def test_the_resumed_answer_is_recorded_the_same_way_the_chat_face_records_one(wired, monkeypatch):
    """`_record_assistant_turn` used `outcome.output or f"({outcome.status})"` while the chat face used
    `core.agent.loop.run.transcript_text`."""
    client, conn = wired
    session_id = client.post("/api/v1/sessions", json={"title": "silent"}).json()["id"]
    approval_id = _paused_cloud_turn(conn, session_id=session_id, trace_id="trace-silent")

    from core.agent.loop import run as run_mod

    async def fake_resume(conn_, trace_id, **_kwargs):
        with conn_:
            conn_.execute("UPDATE runs SET status = 'error' WHERE trace_id = ?", (trace_id,))
        return run_mod.RunOutcome(trace_id, "error", "")  # no text at all

    monkeypatch.setattr("core.agent.loop.resume.resume_run", fake_resume)
    client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True})

    # The ROWS, not `sessions.history()`.
    rows = conn.execute(
        "SELECT content FROM messages WHERE session_id = ? AND role = 'assistant' "
        "ORDER BY seq", (session_id,)).fetchall()
    assert rows, "the resumed leg recorded no assistant turn at all"
    said = rows[-1]["content"]
    assert said.strip() != "(error)", 'the conversation shows a bare status where the chat face would show a sentence'
    assert said == run_mod.transcript_text(run_mod.RunOutcome("trace-silent", "error", "")), (
        "the two recording paths disagree about what an empty outcome reads as")


def test_a_stop_that_races_the_grant_leaves_one_bubble_not_two(wired, monkeypatch):
    """A card can be approved and a stop can land before the resume it triggers actually claims the run."""
    client, conn = wired
    session_id = client.post("/api/v1/sessions", json={"title": "racy"}).json()["id"]
    trace_id = "trace-racy"
    approval_id = _paused_cloud_turn(conn, session_id=session_id, trace_id=trace_id)

    # THE PAUSE BUBBLE, as the real pipeline writes it before this fixture skips straight
    # to a parked row: a real assistant message `settle_turn` has something to rewrite.
    sessions_mod.append(conn, session_id, "assistant",
                        "Paused: answering this needs your one-tap grant.",
                        trace_id=trace_id, status="needs_approval")
    conn.commit()

    from core.runs import cancel as cancel_mod
    from core.agent.loop import replay as replay_mod

    real_plan_resume = replay_mod.plan_resume
    calls = {"n": 0}

    def racy_plan_resume(conn_, trace_id_, **kwargs):
        calls["n"] += 1
        plan = real_plan_resume(conn_, trace_id_, **kwargs)
        if calls["n"] == 2:
            # Call #1 is the route's own pre-check, above `resume_anywhere`, and it reads the run exactly as
            # the tap left it.
            cancel_mod.request(conn_, trace_id_, by="owner")
        return plan

    monkeypatch.setattr(replay_mod, "plan_resume", racy_plan_resume)

    decided = client.post(f"/api/v1/approvals/{approval_id}/decide",
                          json={"content_sha256": shown(client, approval_id),
                                "approve": True})
    assert decided.status_code == 200, decided.text
    assert calls["n"] >= 2, "the race never reached resume_run's own plan_resume call"

    rows = conn.execute(
        "SELECT content, status FROM messages WHERE session_id = ? AND role = 'assistant' "
        "ORDER BY seq", (session_id,)).fetchall()
    assert len(rows) == 1, f'expected the pause bubble settled in place, found {len(rows)} assistant rows'
    assert rows[0]["status"] == "cancelled", "the settled bubble should carry the stop's own status"


def _another_resume_wins(monkeypatch, *, answer: str, when) -> dict:
    """Make ANOTHER resume — a CLI or scheduler one, say."""
    from core.agent.loop import replay as replay_mod
    from core.agent.loop import run as run_mod
    from core.agent.subagents import tasks as subagents_tasks

    real_plan_resume, real_claim = replay_mod.plan_resume, replay_mod.claim_resume
    calls = {"n": 0, "won": False}

    def racy_plan_resume(conn_, trace_id_, **kwargs):
        calls["n"] += 1
        plan = real_plan_resume(conn_, trace_id_, **kwargs)
        if not calls["won"] and when(calls["n"]):
            calls["won"] = True
            assert real_claim(conn_, plan), "the other resume's claim"
            with conn_:
                conn_.execute("UPDATE runs SET status = 'ok', output = ?, ended_ts = ? "
                              "WHERE trace_id = ?", (answer, now_ms(), trace_id_))
            sessions_mod.record_outcome(conn_, trace_id_,
                                        run_mod.RunOutcome(trace_id_, "ok", answer),
                                        deliver_leg=subagents_tasks.deliver_leg)
        return plan

    monkeypatch.setattr(replay_mod, "plan_resume", racy_plan_resume)
    return calls


def test_a_resume_that_races_another_resume_leaves_one_bubble(wired, monkeypatch):
    """The sibling of the stop race: here the claim is lost to a resume that WON."""
    client, conn = wired
    session_id = client.post("/api/v1/sessions", json={"title": "racy"}).json()["id"]
    trace_id = "trace-two-resumes"
    approval_id = _paused_cloud_turn(conn, session_id=session_id, trace_id=trace_id)
    # Call #1 is the route's own pre-check; #2 is `resume_run`'s own read, and the other
    # resume lands between it and this resume's claim.
    calls = _another_resume_wins(monkeypatch, answer="The winner's answer.",
                                 when=lambda n: n == 2)

    decided = client.post(f"/api/v1/approvals/{approval_id}/decide",
                          json={"content_sha256": shown(client, approval_id),
                                "approve": True})
    assert decided.status_code == 200, decided.text
    assert calls["won"], "the race never reached resume_run's own plan_resume call"

    rows = conn.execute(
        "SELECT content, status FROM messages WHERE session_id = ? AND role = 'assistant' "
        "ORDER BY seq", (session_id,)).fetchall()
    assert [(r["content"], r["status"]) for r in rows] == [("The winner's answer.", "ok")], (
        f"expected one bubble with the winner's answer, found {[dict(r) for r in rows]}")


def test_a_background_task_whose_resume_races_another_leaves_one_report(wired, monkeypatch):
    """The same race on a background task's card: the tap resumes it detached, another resume wins."""
    import threading
    import time

    from core.agent.subagents import tasks as subagents

    client, conn = wired
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    monkeypatch.setattr(subagents, "SLOTS", subagents.SubagentSlots(2))
    session_id = client.post("/api/v1/sessions", json={"title": "racy"}).json()["id"]
    parent, child = "trace-the-turn", "trace-the-task"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, "
        "conversation_id, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (parent, "look it up", "health", "hard", "claude_code", now_ms() - 20000,
         now_ms() - 15000, "ok", session_id, "chat"))
    conn.commit()
    sessions_mod.append(conn, session_id, "assistant", "Started it in the background.",
                        trace_id=parent, status="ok")
    approval_id = _paused_cloud_turn(conn, session_id=session_id, trace_id=child)
    conn.execute("UPDATE runs SET parent_trace_id = ?, depth = 1, title = 'look it up', "
                 "source = 'subagent' WHERE trace_id = ?", (parent, child))
    conn.commit()
    from core.agent.loop import replay as replay_mod
    replay_mod.checkpoint(conn, child, "subagent_spec", {"effort": "standard", "web": False})
    # The detached leg's own `plan_resume` is the first one made on its thread.
    calls = _another_resume_wins(
        monkeypatch, answer="The winner's report.",
        when=lambda n: threading.current_thread().name.startswith("resume-"))

    decided = client.post(f"/api/v1/approvals/{approval_id}/decide",
                          json={"content_sha256": shown(client, approval_id),
                                "approve": True})
    assert decided.status_code == 200, decided.text
    assert decided.json()["background"] is True
    deadline = time.monotonic() + 10
    while (child in subagents._RESUMING or not calls["won"]) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls["won"], "the race never reached the detached leg's own plan_resume call"
    time.sleep(0.2)

    rows = conn.execute("SELECT content, status, kind FROM messages WHERE trace_id = ? "
                        "ORDER BY id", (child,)).fetchall()
    assert [(r["status"], r["kind"]) for r in rows] == [("ok", "subagent")], "expected the winner's report once"
    assert "The winner's report." in rows[0]["content"]
    assert "another resume claimed" not in rows[0]["content"]


# EIGHT TESTS LEFT THIS SECTION with the lane they were about.
