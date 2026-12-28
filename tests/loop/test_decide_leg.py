"""A tap is answered when its leg is TAKEN UP, not when the leg ends."""

from __future__ import annotations

import gc
import json
import os
import threading
import time

import pytest

from core.agent.loop import relay as relay_mod, replay as replay_mod, runbus
from core.security.turn import MintRefused
from core.sessions import store as sessions_mod
from tests.doubles import shown, wait_for_the_leg, wait_until
from core.types import now_ms
from tests.loop.test_approval_chain import _approve, _held, _leg_answers, wired  # noqa: F401
from tests.loop.test_turn_in_the_room import HOLD, _ARoom

TRACE = "t-weather"


@pytest.fixture(autouse=True)
def _a_bus_with_no_history():
    """Every test here runs the same trace, and the bus keeps a trace's frames for the process."""
    runbus._reset_for_tests()
    yield
    runbus._reset_for_tests()
    gc.collect()


def _a_slow_leg(monkeypatch, *, answer: str = "64°F now, 42°F tonight.", then=None):
    """An executor that is still working until the test says otherwise."""
    started, release, seen = threading.Event(), threading.Event(), []

    async def executed(task, route, ctx, sink, **kwargs):
        seen.append(kwargs)
        started.set()
        release.wait(30)
        if then is not None:
            raise then
        return "ok", answer, 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", executed)
    return started, release, seen


def _decisions(conn, card: int) -> list[tuple]:
    return conn.execute("SELECT decision, decided_at, decided_by FROM approvals WHERE id = ?",
                        (card,)).fetchall()


def _answered(conn, bubble_id: int):
    return conn.execute("SELECT content, status FROM messages WHERE id = ?", (bubble_id,)
                        ).fetchone()


def test_a_tap_is_answered_while_its_leg_is_still_running(wired, monkeypatch):
    client, conn = wired
    session_id = sessions_mod.create(conn, title="slow").id
    _, bubble, (card,) = _held(conn, session_id)
    started, release, _seen = _a_slow_leg(monkeypatch)

    began = time.monotonic()
    decided = _approve(client, card)
    answered_in = time.monotonic() - began

    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert (body["resumed"], body["status"], body["trace_id"]) == (True, "running", TRACE), body
    assert "output" not in body, "the answer waited for the leg's words"
    assert body["decided_at"] and body["scope"] is None and body["decision"] == "approved"
    assert started.wait(10), "the leg never began"
    assert not release.is_set(), "the answer came after the leg was let go"
    assert answered_in < 10

    # THE LEG IS GOING, AND THE CARD IS DECIDED ONCE: the run is the leg's, the transcript still
    # says it is paused, and the stream carries the `resumed` marker a tab follows from.
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (TRACE,)
                        ).fetchone()["status"] == "running"
    assert _answered(conn, bubble.id)["status"] == "needs_approval"
    assert runbus.is_live(TRACE)
    # The door's reopen (before the thread) and `resume_run`'s own (after its claim), as in the room lane.
    assert [n for n, _ in runbus.backlog_of(TRACE)].count("resumed") >= 1
    assert len(_decisions(conn, card)) == 1

    release.set()
    wait_for_the_leg(TRACE)
    answered = _answered(conn, bubble.id)
    assert (answered["status"], answered["content"]) == ("ok", "64°F now, 42°F tonight.")
    ending = [p for n, p in runbus.backlog_of(TRACE) if n == "done"][-1]
    assert ending["status"] == "ok" and ending["resumed"] is True
    assert not runbus.is_live(TRACE)


def test_the_stream_a_tap_opens_straight_away_follows_the_leg_and_not_the_pause(
        wired, monkeypatch):
    """The browser posts the tap and opens `runs/{id}/stream` at once (`useChatTurn.resume`)."""
    import asyncio

    import httpx

    from tests.loop.test_approval_chain import TOKEN, _leg_answers

    client, conn = wired
    session_id = sessions_mod.create(conn, title="followed").id
    _, _, (card,) = _held(conn, session_id)
    sha = shown(client, card)
    gate, real_mint = threading.Event(), relay_mod._mint_for_a_resume

    def held_mint(work_conn, trace_id):
        gate.wait(30)
        return real_mint(work_conn, trace_id)

    monkeypatch.setattr(relay_mod, "_mint_for_a_resume", held_mint)
    _leg_answers(monkeypatch)

    async def tap_and_open_the_stream():
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1",
                                     headers={"Authorization": f"Bearer {TOKEN}"}) as door:
            posted = asyncio.create_task(door.post(
                f"/api/v1/approvals/{card}/decide", json={"content_sha256": sha,
                                                          "decision": "approve"}))
            # The POST is in the handler, waiting on `taken`: it has reopened the topic and the mint is held. If the fix is gone the
            # topic is never reopened here, the wait runs out, and the stream below finds the pause and fails on what it says.
            await wait_until(lambda: "resumed" in [name for name, _ in runbus.backlog_of(TRACE)], bound=5)
            streamed = asyncio.create_task(door.get(f"/api/v1/runs/{TRACE}/stream"))
            await wait_until(lambda: runbus._TOPICS[TRACE].subs, bound=5)      # and the stream is following the topic
            gate.set()
            return await asyncio.gather(posted, streamed)

    posted, streamed = asyncio.run(tap_and_open_the_stream())

    assert posted.status_code == 200 and posted.json()["status"] == "running", posted.text
    names = [line[7:].strip() for line in streamed.text.splitlines() if line.startswith("event: ")]
    assert names[0] == "accepted" and "resumed" in names and names[-1] == "done", names
    assert names.count("done") == 1, f"the pause was replayed as an ending: {names}"
    ending = [json.loads(line[6:]) for line in streamed.text.splitlines()
              if line.startswith("data: ")][-1]
    assert (ending["status"], ending["resumed"]) == ("ok", True), ending


def test_the_host_lanes_topic_is_live_before_its_thread_has_done_anything(wired, monkeypatch):
    """The same invariant without a browser: the moment `_resume_here_detached` returns, before the leg has minted."""
    import concurrent.futures

    from core.db import migrate as migrations

    _client, conn = wired
    session_id = sessions_mod.create(conn, title="reopened").id
    _held(conn, session_id)
    release = threading.Event()

    def refused(*_a, **_k):
        release.wait(30)
        raise MintRefused("held, then refused")

    monkeypatch.setattr("core.security.turn.begin_turn", refused)
    taken: concurrent.futures.Future = concurrent.futures.Future()
    relay_mod._resume_here_detached(migrations.db_path(), TRACE, here=False, finish=None,
                                    taken=taken)

    assert runbus.is_live(TRACE), "the topic still holds the pause"
    assert "resumed" in [n for n, _ in runbus.backlog_of(TRACE)]
    release.set()
    with pytest.raises(MintRefused):
        taken.result(timeout=10)
    wait_for_the_leg(TRACE)
    assert not runbus.is_live(TRACE), "a leg that could not start left the topic live for ever"


def test_a_leg_that_never_took_the_run_does_not_leave_the_reopened_topic_live(wired, monkeypatch):
    """A resume that loses its claim to a run that already ended."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="lost claim").id
    _, _, (card,) = _held(conn, session_id)

    async def returns_at_once(conn_, trace_id, **_kwargs):
        return relay_mod.RunOutcome(trace_id, "error", "cannot resume: another resume won")

    monkeypatch.setattr("core.agent.loop.resume.resume_run", returns_at_once)
    decided = _approve(client, card)

    assert decided.status_code == 200, decided.text
    wait_for_the_leg(TRACE)
    assert not runbus.is_live(TRACE), "the reopened topic was left live for ever"
    ending = [p for n, p in runbus.backlog_of(TRACE) if n == "done"][-1]
    assert ending["status"] == "needs_approval" and ending["resumed"] is False, ending


def test_an_edited_approval_is_answered_early_and_the_leg_runs_the_edit(wired, monkeypatch):
    """The amended path keeps its order: validated and minted before anything is recorded."""
    from tests.security.test_edit_before_approve import _paused_run

    client, conn = wired
    approval_id = _paused_run(conn)
    started, release, seen = _a_slow_leg(monkeypatch)
    amended = {"command": "git push origin feature-branch"}

    response = client.post(f"/api/v1/approvals/{approval_id}/decide",
                           json={"content_sha256": shown(client, approval_id),
                                 "decision": "approve", "amended_input": amended})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["resumed"], body["status"], body["amended"]) == (True, "running", True), body
    assert started.wait(10) and not release.is_set()
    held = seen[0]["approved_call"]
    assert held["amended"] is True and held["arguments"] == amended, held
    row = conn.execute("SELECT amended_json, amended_sha256 FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["amended_json"] and row["amended_sha256"], "the edit is not on the decision"
    release.set()
    wait_for_the_leg("trace-edit")


def test_a_tap_whose_card_changed_starts_no_leg(wired, monkeypatch):
    """THE DECISION BINDING is checked before anything is recorded or started."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="bound").id
    _, _, (card,) = _held(conn, session_id)

    async def never(*_a, **_k):
        pytest.fail("a leg was started for a card the tap did not bind")

    monkeypatch.setattr(relay_mod, "resume_taken", never)
    tapped = client.post(f"/api/v1/approvals/{card}/decide",
                         json={"content_sha256": "0" * 64, "decision": "approve"})

    assert tapped.status_code == 409 and tapped.json()["error"] == "changed", tapped.text
    assert _decisions(conn, card)[0]["decision"] is None


def test_a_retry_after_a_timeout_records_nothing_and_starts_nothing(wired, monkeypatch):
    """The browser gave up at 20 seconds on a tap that had landed, and asks again."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="retry").id
    _, _, (card,) = _held(conn, session_id)
    started, release, seen = _a_slow_leg(monkeypatch)
    first = _approve(client, card)
    assert first.status_code == 200 and started.wait(10)
    recorded = [tuple(r) for r in _decisions(conn, card)]

    same = _approve(client, card)
    opposite = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "deny"})
    here = client.post(f"/api/v1/approvals/{card}/decide", json={"decision": "here"})

    for retry in (same, opposite):
        assert retry.status_code == 409, retry.text
        assert retry.json() == {"error": "conflict", "detail": "that approval is not pending"}
    assert here.status_code == 400, "the third answer was not refused for a card that cannot take it"
    assert [tuple(r) for r in _decisions(conn, card)] == recorded, "a retry rewrote the decision"
    assert len(seen) == 1, "a retry started a second leg"
    assert conn.execute("SELECT resumed_count FROM runs WHERE trace_id = ?", (TRACE,)
                        ).fetchone()[0] == 1

    # THE READ-BACK a client makes when the answer never came: the card says what was recorded.
    card_now = client.get(f"/api/v1/approvals/{card}").json()
    assert (card_now["decision"], card_now["scope"], card_now["decided_via"]) == (
        "approved", None, "single")
    assert card_now["decided_at"] == recorded[0][1]
    release.set()
    wait_for_the_leg(TRACE)


def test_a_retried_edit_on_a_decided_card_is_not_pending_not_a_refused_amendment(
        wired, monkeypatch):
    """The retry guard let a decided card on to the amendment arm."""
    from tests.security.test_edit_before_approve import _paused_run

    client, conn = wired
    approval_id = _paused_run(conn)
    started, release, _seen = _a_slow_leg(monkeypatch)
    body = {"content_sha256": shown(client, approval_id), "decision": "approve",
            "amended_input": {"command": "git push origin feature-branch"}}
    first = client.post(f"/api/v1/approvals/{approval_id}/decide", json=body)
    assert first.status_code == 200 and started.wait(10), first.text
    # THE LEG HAS MOVED ON: it parked again on a later call, so the newest checkpoint is no longer
    # the one the first tap's card was about.
    held = replay_mod.last_checkpoint(conn, "trace-edit", "pending_approval")
    replay_mod.checkpoint(conn, "trace-edit", "pending_approval", {**held, "span_id": "toolu_later"})

    again = client.post(f"/api/v1/approvals/{approval_id}/decide", json=body)
    other_edit = client.post(f"/api/v1/approvals/{approval_id}/decide",
                             json={**body, "amended_input": {"command": "rm -rf /"}})

    for retry in (again, other_edit):
        assert retry.status_code == 409, retry.text
        assert retry.json() == {"error": "conflict", "detail": "that approval is not pending"}
    row = conn.execute("SELECT amended_json FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert json.loads(row["amended_json"]) == {"command": "git push origin feature-branch"}, (
        "a retry rewrote the edit the first tap authorised")
    release.set()
    wait_for_the_leg("trace-edit")


def test_a_pending_card_whose_run_is_still_going_still_says_to_tap_again(wired):
    """`not_paused` is for a card that is early, and only that: nothing is decided."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="early").id
    _, _, (card,) = _held(conn, session_id)
    conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = ?", (TRACE,))
    conn.commit()

    tapped = _approve(client, card)

    assert tapped.status_code == 409 and tapped.json()["error"] == "not_paused", tapped.text
    assert _decisions(conn, card)[0]["decision"] is None


def test_a_card_tapped_while_the_last_leg_still_holds_the_run_decides_nothing(wired):
    """The run parked, but the leg before it had not let go yet; the tap was recorded, its resume was refused as "in flight"
    and the run sat on a decided card. A tap in that window is early: nothing is decided, and the next one carries the run on."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="early leg").id
    _, _, (card,) = _held(conn, session_id)
    relay_mod._claim_the_leg(TRACE)
    try:
        tapped = _approve(client, card)
    finally:
        relay_mod._let_go_of_the_leg(TRACE)

    assert tapped.status_code == 409 and tapped.json()["error"] == "not_paused", tapped.text
    assert _decisions(conn, card)[0]["decision"] is None


def test_a_resume_that_cannot_start_leaves_the_decision_and_the_paused_run(wired, monkeypatch):
    """Before the leg is taken up the failure is the answer: decided, not resumed."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="refused").id
    _, bubble, (card,) = _held(conn, session_id)

    def refused(*_a, **_k):
        raise MintRefused("the sentinel would not mint a capability")

    monkeypatch.setattr("core.security.turn.begin_turn", refused)
    decided = _approve(client, card)

    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert (body["ok"], body["status"], body["resumed"]) == (False, "failed", False), body
    assert "still paused" in body["output"] and "MintRefused" in body["error"]
    assert "from the run itself" not in body["output"], "the sentence sends the owner to a control that does not exist"
    assert "Send a message in this chat to close the run" in body["output"], "a refusal is not retried, so the way out is said"
    assert _decisions(conn, card)[0]["decision"] == "approved"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (TRACE,)
                        ).fetchone()["status"] == "needs_approval"
    assert _answered(conn, bubble.id)["status"] == "needs_approval"
    assert not runbus.is_live(TRACE)


def test_a_leg_that_dies_after_the_answer_is_told_where_the_owner_is_listening(
        wired, monkeypatch):
    """The tap was answered `running`; then the model fell over."""
    client, conn = wired
    session_id = sessions_mod.create(conn, title="dies").id
    _, bubble, (card,) = _held(conn, session_id)
    started, release, _ = _a_slow_leg(monkeypatch, then=RuntimeError("the model fell over"))

    decided = _approve(client, card)
    assert decided.status_code == 200 and decided.json()["status"] == "running"
    assert started.wait(10)
    release.set()
    wait_for_the_leg(TRACE)

    ending = [p for n, p in runbus.backlog_of(TRACE) if n == "done"][-1]
    assert (ending["status"], ending["reason"], ending["resumed"]) == ("error", "crash", True)
    assert "the model fell over" in ending["output"]
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (TRACE,)).fetchone()
    assert (row["status"], row["output"]) == ("error", ending["output"])
    told = _answered(conn, bubble.id)
    assert told["status"] == "error" and "the model fell over" in told["content"], dict(told)
    assert not runbus.is_live(TRACE)


@pytest.fixture
def in_the_room(wired, monkeypatch):
    """The decide route with a room behind it: the real client over a real socket."""
    client, conn = wired
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", "the-shared-cell-bearer-not-a-real-secret")
    yield client, conn
    os.environ.pop("OPENASSIST_CELL_URL", None)


def test_the_room_lane_answers_when_the_room_accepts_the_leg(in_the_room, monkeypatch):
    client, conn = in_the_room
    session_id = sessions_mod.create(conn, title="room").id
    _, bubble, (card,) = _held(conn, session_id)
    release = threading.Event()
    room = _ARoom([("resumed", {"trace_id": TRACE}), ("live", {}), (HOLD, release),
                   ("done", {"trace_id": TRACE, "status": "ok", "output": "carried on",
                             "resumed": True})])
    with room as url:
        monkeypatch.setenv("OPENASSIST_CELL_URL", url)
        decided = _approve(client, card)

        assert decided.status_code == 200, decided.text
        body = decided.json()
        assert (body["resumed"], body["status"]) == (True, "running"), body
        assert [p["trace_id"] for p in room.posted] == [TRACE], "the room was asked once"
        assert not release.is_set(), "the answer waited for the room's stream to end"
        assert runbus.is_live(TRACE)
        assert _answered(conn, bubble.id)["status"] == "needs_approval"

        release.set()
        wait_for_the_leg(TRACE)

    answered = _answered(conn, bubble.id)
    assert (answered["status"], answered["content"]) == ("ok", "carried on"), (
        "the leg's ending was not written into the conversation by the relay")
    assert [p for n, p in runbus.backlog_of(TRACE) if n == "done"][-1]["status"] == "ok"
    assert len(_decisions(conn, card)) == 1


def test_a_room_that_is_not_there_is_the_answer_not_a_silent_pause(in_the_room, monkeypatch):
    client, conn = in_the_room
    session_id = sessions_mod.create(conn, title="down").id
    _, _, (card,) = _held(conn, session_id)
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://127.0.0.1:1")

    decided = _approve(client, card)

    body = decided.json()
    assert (body["ok"], body["status"], body["resumed"]) == (False, "failed", False), body
    assert "still paused" in body["output"]
    assert _decisions(conn, card)[0]["decision"] == "approved"
    ending = [p for n, p in runbus.backlog_of(TRACE) if n == "done"][-1]
    assert ending["resumed"] is False and ending["status"] == "needs_approval", (
        "the topic the reopen cleared was left live for ever")
    assert not runbus.is_live(TRACE)


@pytest.mark.parametrize("lane", ["host", "room"])
def test_a_resume_that_cannot_start_is_answered_failed_even_when_its_leg_is_slow_to_let_go(wired, monkeypatch, lane):
    """The leg's thread told the tap it failed and only then let go of its claim: on a slow machine (GitHub's runners) the route read the
    claim as another tap's leg and answered "Already resuming" while nothing ran. The claim goes first; this holds the let-go open to prove it."""
    client, conn = wired
    if lane == "room":
        monkeypatch.setenv("OPENASSIST_CELL_TOKEN", "the-shared-cell-bearer-not-a-real-secret")
        monkeypatch.setenv("OPENASSIST_CELL_URL", "http://127.0.0.1:1")
    session_id = sessions_mod.create(conn, title=f"slow let-go, {lane}").id
    _, _, (card,) = _held(conn, session_id)
    real_let_go = relay_mod._let_go_of_the_leg

    def slow_let_go(trace_id):
        time.sleep(0.3)
        real_let_go(trace_id)

    monkeypatch.setattr(relay_mod, "_let_go_of_the_leg", slow_let_go)
    monkeypatch.setattr("core.security.turn.begin_turn",
                        lambda *_a, **_k: (_ for _ in ()).throw(MintRefused("the sentinel would not mint a capability")))

    body = _approve(client, card).json()

    assert (body.get("ok"), body["status"], body["resumed"]) == (False, "failed", False), body
    assert not relay_mod.leg_in_flight(TRACE)


def test_a_room_leg_that_fails_before_it_starts_is_written_into_the_conversation(
        in_the_room, monkeypatch):
    """The room took the leg and then could not start it (`cell/api._a_resume_that_died`'s unclaimed ending)."""
    client, conn = in_the_room
    session_id = sessions_mod.create(conn, title="unclaimed").id
    _, bubble, (card,) = _held(conn, session_id)
    said = "Your decision is recorded, but continuing this run failed before it started."
    room = _ARoom([("resumed", {"trace_id": TRACE}), ("live", {}),
                   ("done", {"trace_id": TRACE, "status": "needs_approval", "resumed": False,
                             "output": said})])
    with room as url:
        monkeypatch.setenv("OPENASSIST_CELL_URL", url)
        decided = _approve(client, card)
        assert decided.status_code == 200 and decided.json()["resumed"] is True
        wait_for_the_leg(TRACE)

    told = _answered(conn, bubble.id)
    assert said in told["content"] and told["status"] == "needs_approval", dict(told)
    assert [p for n, p in runbus.backlog_of(TRACE) if n == "done"][-1]["resumed"] is False


def _the_sentinel(monkeypatch, *, up: threading.Event, tried: list):
    """`turn.begin_turn` as the sentinel being down (nothing ran, so asking again is safe) until `up` is set."""
    from core.security import turn as turn_mod
    from core.security.turn import MintUnavailable

    real = turn_mod.begin_turn

    def mint(*args, **kwargs):
        tried.append(args[0] if args else kwargs.get("trace_id"))
        if not up.is_set():
            raise MintUnavailable("the sentinel is not answering")
        return real(*args, **kwargs)

    monkeypatch.setattr(turn_mod, "begin_turn", mint)


def _until(condition, bound: float = 15.0):
    deadline = time.monotonic() + bound
    while not condition():
        assert time.monotonic() < deadline, "the condition never held"
        time.sleep(0.02)


def test_an_approve_the_sentinel_could_not_carry_on_is_not_lost_it_is_tried_again_and_the_bubble_says_so(wired, monkeypatch):
    """The sentinel was down for the tap: the decision stood."""
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="sentinel down").id
    _, bubble, (card,) = _held(conn, session_id)
    up, tried = threading.Event(), []
    _the_sentinel(monkeypatch, up=up, tried=tried)
    monkeypatch.setattr(resume_retry, "WAITS_S", (0.05,) * 400)
    _a_slow_leg(monkeypatch, answer="carried on by itself")[1].set()

    decided = _approve(client, card)

    body = decided.json()
    assert (body["ok"], body["status"], body["resumed"]) == (False, "failed", False), body
    assert "from the run itself" not in body["output"] and "sentinel could not be reached" in body["output"] and "tries again by itself" in body["output"], body["output"]
    told = _answered(conn, bubble.id)
    assert told["status"] == "needs_approval" and told["content"] == body["output"], dict(told)
    assert "one tap runs it" not in told["content"]
    assert _decisions(conn, card)[0]["decision"] == "approved"
    _until(lambda: len(tried) >= 3)                                           # it keeps asking while the sentinel is down, and nothing ran
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (TRACE,)).fetchone()["status"] == "needs_approval"

    up.set()                                                                  # the sentinel is back: the retry carries the run on, once
    _until(lambda: _answered(conn, bubble.id)["status"] == "ok")
    wait_for_the_leg(TRACE)
    assert _answered(conn, bubble.id)["content"] == "carried on by itself"
    assert conn.execute("SELECT resumed_count FROM runs WHERE trace_id = ?", (TRACE,)).fetchone()[0] == 1


def test_a_retry_stops_when_the_run_is_no_longer_waiting_and_when_it_runs_out_of_tries(wired, monkeypatch):
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="gives up").id
    _, bubble, (card,) = _held(conn, session_id)
    up, tried = threading.Event(), []
    _the_sentinel(monkeypatch, up=up, tried=tried)
    monkeypatch.setattr(resume_retry, "WAITS_S", (0.05,) * 3)

    assert _approve(client, card).json()["resumed"] is False
    _until(lambda: _answered(conn, bubble.id)["content"] == resume_retry.GAVE_UP)
    assert len(tried) == 1 + 3, "one try for the tap and one for each wait"
    assert "Send a message in this chat to close it" in resume_retry.GAVE_UP


def test_a_message_that_closes_the_paused_run_ends_the_retry(wired, monkeypatch):
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="closed meanwhile").id
    _, _, (card,) = _held(conn, session_id)
    up, tried = threading.Event(), []
    _the_sentinel(monkeypatch, up=up, tried=tried)
    monkeypatch.setattr(resume_retry, "WAITS_S", (0.3,) * 20)

    assert _approve(client, card).json()["resumed"] is False
    conn.execute("UPDATE runs SET status = 'cancelled' WHERE trace_id = ?", (TRACE,))
    conn.commit()
    time.sleep(1.0)
    up.set()
    time.sleep(0.6)
    assert len(tried) == 1, f"the retry went on asking for a run that was closed: {tried}"


def test_a_restart_carries_on_what_the_owner_approved_and_the_console_never_resumed(wired, monkeypatch):
    """The retry's thread dies with the console, so the boot starts it again from the rows: a card approved."""
    from core.db import migrate as migrations
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="restarted").id
    _, bubble, (card,) = _held(conn, session_id)
    _, old_bubble, (old_card,) = _held(conn, session_id, trace="t-old", spans=("toolu_old",), question="and last week")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_by = 'owner' WHERE id = ?", (now_ms(), card))
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_by = 'owner' WHERE id = ?", (now_ms() - resume_retry.RECENT_MS - 1000, old_card))
    conn.commit()
    _leg_answers(monkeypatch, "carried on after the restart")

    assert resume_retry.on_boot(conn, migrations.db_path(), waits=(0.0,)) == [TRACE]

    _until(lambda: _answered(conn, bubble.id)["status"] == "ok")
    wait_for_the_leg(TRACE)
    assert _answered(conn, bubble.id)["content"] == "carried on after the restart"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-old'").fetchone()["status"] == "needs_approval", "an approval from days ago was carried on"
    assert _answered(conn, old_bubble.id)["status"] == "needs_approval"


@pytest.fixture
def keyed(monkeypatch):
    """The console holds the decision key, as it does in a split deployment (`decision_mac`): a row the room wrote carries no tag it can produce."""
    from core.security import decision_mac

    monkeypatch.setenv(decision_mac.KEY_ENV, "a-test-approval-key-not-a-real-one")


def _nothing_is_minted_or_posted(monkeypatch) -> list:
    """Every way the console would start a leg at boot, recorded: the capability mint and the post to the room."""
    from core.clients import cell as cell_client
    from core.security import turn as turn_mod

    asked: list = []
    monkeypatch.setattr(turn_mod, "begin_turn", lambda *a, **k: asked.append(("mint", a)) or "")
    monkeypatch.setattr(cell_client, "post_resume", lambda *a, **k: asked.append(("post", a)) or {})
    monkeypatch.setattr(relay_mod, "resume_taken", lambda *a, **k: asked.append(("resume_taken", a)))
    return asked


def test_a_restart_carries_on_nothing_for_an_approval_the_room_wrote(wired, keyed, monkeypatch):
    """THE WALL (idn-09): the room mounts this database read-write, so an approved row with a recent `decided_at`."""
    from core.db import migrate as migrations
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="forged").id
    _, bubble, (card,) = _held(conn, session_id)
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_by = 'owner' WHERE id = ?", (now_ms(), card))     # no decided_mac: the room cannot make one
    conn.commit()
    asked = _nothing_is_minted_or_posted(monkeypatch)

    assert resume_retry.on_boot(conn, migrations.db_path(), waits=(0.0,)) == []
    resume_retry.stop()

    assert asked == [], f"the console started a leg for a row the room wrote: {asked}"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?", (TRACE,)).fetchone()["status"] == "needs_approval"
    assert _answered(conn, bubble.id)["status"] == "needs_approval"


def test_a_restart_carries_on_the_approval_the_owner_tapped_when_the_key_vouches_for_it(wired, keyed, monkeypatch):
    """The control: the same state made by a real tap (the console signs the decision) while the sentinel was down is carried on at the next start."""
    from core.db import migrate as migrations
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="signed").id
    _, bubble, (card,) = _held(conn, session_id)
    up, tried = threading.Event(), []
    _the_sentinel(monkeypatch, up=up, tried=tried)
    monkeypatch.setattr(resume_retry, "WAITS_S", (30.0,))                 # the live retry waits, so the restart is what carries it on

    assert _approve(client, card).json()["resumed"] is False
    assert conn.execute("SELECT decided_mac FROM approvals WHERE id = ?", (card,)).fetchone()["decided_mac"], "the tap was not signed"
    resume_retry.stop()                                                   # the console goes down: its retry thread with it
    up.set()
    _leg_answers(monkeypatch, "carried on by the restart")

    assert resume_retry.on_boot(conn, migrations.db_path(), waits=(0.0,)) == [TRACE]
    _until(lambda: _answered(conn, bubble.id)["status"] == "ok")
    wait_for_the_leg(TRACE)
    assert _answered(conn, bubble.id)["content"] == "carried on by the restart"


def test_the_retry_asks_again_before_each_try_whether_the_decision_is_still_the_keys(wired, keyed, monkeypatch):
    """A retry started by a real tap checks `plan_resume` before every try too: a decision row rewritten in the gap (the tag no longer matches) is not carried on."""
    from core.agent.loop import resume_retry

    client, conn = wired
    session_id = sessions_mod.create(conn, title="rewritten").id
    _, _, (card,) = _held(conn, session_id)
    up, tried = threading.Event(), []
    _the_sentinel(monkeypatch, up=up, tried=tried)
    monkeypatch.setattr(resume_retry, "WAITS_S", (0.3,) * 20)

    assert _approve(client, card).json()["resumed"] is False
    conn.execute("UPDATE approvals SET decided_at = decided_at + 1 WHERE id = ?", (card,))      # the tag binds `decided_at`
    conn.commit()
    up.set()
    time.sleep(1.2)
    assert len(tried) == 1, f"the retry went on to mint for a decision the key no longer vouches for: {tried}"


def _no_threads_for(monkeypatch, prefix: str):
    real = threading.Thread.start

    def start(self):
        if self.name.startswith(prefix):
            raise RuntimeError("can't start new thread")
        return real(self)

    monkeypatch.setattr(threading.Thread, "start", start)


@pytest.mark.parametrize("lane", ["host", "room"])
def test_a_leg_whose_thread_cannot_start_leaves_no_claim_and_no_live_topic(wired, monkeypatch, lane):
    """The claim is taken before the thread that releases it exists: a `start()` that raises."""
    import concurrent.futures

    from core.db import migrate as migrations

    _client, conn = wired
    session_id = sessions_mod.create(conn, title=f"no threads, {lane}").id
    _held(conn, session_id)
    _no_threads_for(monkeypatch, "resume-")
    path = migrations.db_path()

    with pytest.raises(RuntimeError, match="can't start new thread"):
        if lane == "host":
            relay_mod._resume_here_detached(path, TRACE, here=False, finish=None, taken=concurrent.futures.Future())
        else:
            relay_mod.resume_in_the_room(path, TRACE)

    assert TRACE not in relay_mod._RESUMING, "the claim outlived the leg that never started"
    assert not runbus.is_live(TRACE), "the topic the reopen made live has no leg to end it"
    monkeypatch.undo()
    relay_mod._claim_the_leg(TRACE)                                   # and the run can be claimed again
    relay_mod._let_go_of_the_leg(TRACE)


def test_a_retry_whose_thread_cannot_start_is_not_marked_as_trying(wired, monkeypatch):
    from core.agent.loop import resume_retry

    _client, conn = wired
    _no_threads_for(monkeypatch, "resume-retry-")

    assert resume_retry.keep_trying(conn.execute("PRAGMA database_list").fetchone()["file"], TRACE, "s1") is False
    assert TRACE not in resume_retry._TRYING, "a run marked as being retried by a thread that never ran is never retried again"


def test_a_refused_resume_is_not_asked_again_and_the_bubble_stops_promising_it(wired, monkeypatch):
    """The sentinel answering no is not the sentinel being down: asking again says no again, 29 times over two hours. The retry stops, and the pause bubble says it has."""
    from core.agent.loop import resume_retry
    from core.security import turn as turn_mod
    from core.security.turn import MintRefused, MintUnavailable

    client, conn = wired
    session_id = sessions_mod.create(conn, title="refused later").id
    _, bubble, (card,) = _held(conn, session_id)
    real, tried = turn_mod.begin_turn, []

    def mint(*args, **kwargs):
        tried.append(1)
        raise (MintUnavailable("down") if len(tried) == 1 else MintRefused("the sentinel would not mint a capability"))

    monkeypatch.setattr(turn_mod, "begin_turn", mint)
    monkeypatch.setattr(resume_retry, "WAITS_S", (0.05,) * 30)

    assert _approve(client, card).json()["resumed"] is False
    _until(lambda: _answered(conn, bubble.id)["content"] == resume_retry.GAVE_UP)
    time.sleep(0.5)
    assert len(tried) == 2, f"a refusal was asked again: {len(tried)} tries"
    assert "tries again by itself" not in _answered(conn, bubble.id)["content"]
    assert real is not None
