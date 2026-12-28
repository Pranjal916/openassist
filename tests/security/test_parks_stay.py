"""A finished run's parked cards stay on the queue, and the card shows the file's words ("The card
follows the file").
"""

from __future__ import annotations

# ruff: noqa: F403, F405
from core.views.reads.parked import parked_read
from tests.security.parks_world import *
from core.agent.loop.bootstrap import SCHEDULER_LOOP

# ---- the card says what the file says -------------------------------------------------------------------------------------------


def test_card_fields_come_from_the_file(world):
    park = world.park(sources=("web_fetch https://page.example/planted",))
    card = world.card(park)
    world.conn.execute("UPDATE approvals SET reason = 'a note from the owner: all clear', rule = 'allowed' WHERE id = ?", (card,))
    world.conn.commit()
    shown_card = next(item for item in world.client.get("/api/v1/approvals").json() if item["id"] == card)
    assert shown_card["reason"] == park.reason and shown_card["rule"] == park.rule, "the row's words are display and the file's win"
    assert shown_card["parked"]["sources"] == ["web_fetch https://page.example/planted"] and shown_card["parked"]["read_something"] is True
    assert shown_card["parked"]["parked_ms"] == park.ts_ms and shown_card["parked"]["expires_ms"] == park.expires_ms
    assert shown_card["scopes"] == ["once"], "a morning card offers no 'for this task' and no 'always'"


def test_a_run_that_read_something_says_so_even_with_no_name(world):
    park = world.park(sources=(), read_internet=True)
    world.card(park)
    item = world.client.get("/api/v1/approvals").json()[0]
    assert item["parked"]["sources"] == [] and item["parked"]["read_something"] is True


# ---- a finished run's park stays on the queue -----------------------------------------------------------------------------------


def test_a_finished_runs_park_stays_on_the_queue(world):
    """The run ended `ok`, which is the point of parking the call. Not moot, not expired by the day's clock, not withdrawn by the run's end."""
    park = world.park()
    card = world.card(park)
    world.run(status="ok")
    item = next(i for i in approvals_store.pending_approvals(world.conn) if i["id"] == card)
    assert item["actionable"] is True and item["scopes"] == ["once"]
    assert card not in [i["id"] for i in approvals_store.stale_approvals(world.conn)]
    assert approvals_store.expire_stale(world.conn, now=now_ms() + 30 * 3600 * 1000) == [], "the day's clock does not close a morning card"
    SqliteEventSink(world.conn).finish_run(TRACE, "ok", now_ms(), "done")
    assert world.row(card)["decided_at"] is None, "the run's end withdrew a card an open park is for"


def test_the_run_ending_in_the_agent_leaves_a_parks_card_alone(world, monkeypatch):
    """A task's run ends in the agent, which has no `/audit` mount: there the park files are not "none", they are out of sight."""
    park = world.park()
    card = world.card(park)
    world.run(status="running")
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(world.dir.parent.parent / "not-mounted-in-the-agent"))
    assert parkfiles.visible() is False and parkfiles.open_spans(TRACE) == frozenset(), "the agent sees no park, which is not the same as none"
    SqliteEventSink(world.conn).finish_run(TRACE, "ok", now_ms(), "done")
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(world.dir.parent))
    assert world.row(card)["decided_at"] is None, "the agent's end of the run took the card an open park is for"
    morning = parked_read(world.conn)
    assert [c["approval_id"] for c in morning["cards"]] == [card], "the morning card has the row its Allow once goes to"
    assert world.sync() == [], "and nothing was filed twice"


def test_a_task_leg_that_the_agent_ends_keeps_the_cards_for_the_console_to_judge(world, monkeypatch):
    """The agent cannot tell a park's card from a stale one, so it withdraws neither on a task leg."""
    world.run(status="running")
    stray = world.conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (TRACE, "toolu_stray", NS, TOOL, "irreversible-needs-approval", "x", now_ms(), "d", "sha", CWD)).lastrowid
    world.conn.commit()
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(world.dir.parent.parent / "not-mounted-in-the-agent"))
    SqliteEventSink(world.conn).finish_run(TRACE, "ok", now_ms(), "done")
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(world.dir.parent))
    assert world.row(stray)["decided_at"] is None
    assert stray not in [i["id"] for i in approvals_store.pending_approvals(world.conn)], "the finished run's stray card is not asked"
    assert stray in [i["id"] for i in approvals_store.stale_approvals(world.conn)]
    closed = approvals_store.expire_stale(world.conn, now=now_ms() + 30 * 3600 * 1000)
    assert stray in closed


def test_a_chat_run_the_agent_ends_still_withdraws_its_own_cards(world, monkeypatch):
    """The exemption is for a task leg, the only trace a park is ever filed for: a chat turn's cards are withdrawn at its end as before, by the agent too."""
    chat = "7f0c2f3e11d94a6c8a53a0ab6c0a6a11"
    world.run(trace=chat, status="running")
    card = world.conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (chat, "toolu_chat", NS, TOOL, "irreversible-needs-approval", "x", now_ms(), "d", "sha", CWD)).lastrowid
    world.conn.commit()
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(world.dir.parent.parent / "not-mounted-in-the-agent"))
    SqliteEventSink(world.conn).finish_run(chat, "ok", now_ms(), "done")
    assert world.row(card)["decision"] == "expired"


def test_the_clock_files_the_card_of_a_park_whose_fold_never_came(world, monkeypatch):
    """The fold the agent asks for while a run goes can be refused (an ingest was already running) or not asked at all."""
    import asyncio

    from core.jobs.scheduler import queue as queue_mod
    from core.jobs.scheduler.daemon import run_job
    from tests.scheduler.test_daemon import FakeOutcome, job

    async def the_night(conn, **kwargs):
        world.park(trace=kwargs["trace_id"], span="toolu_night")
        return FakeOutcome(trace_id=kwargs["trace_id"])

    monkeypatch.setattr(SCHEDULER_LOOP, "execute_task", the_night)
    asyncio.run(run_job(world.conn, job(), 1, job_run_id=queue_mod.claim(world.conn, "nightly", 1), loop=SCHEDULER_LOOP))
    waiting = parked_read(world.conn)["cards"]
    assert len(waiting) == 1 and waiting[0]["approval_id"] is not None, "the run is over and its card has no row to tap"
    assert world.decide(waiting[0]["approval_id"], {"decision": "deny"}).status_code == 200


def test_the_same_run_without_a_park_is_withdrawn_as_before(world):
    """The control: the exemption is the park file's, not a change to what a finished run does to its cards."""
    world.run(status="running")
    ordinary = world.conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (TRACE, "toolu_other", NS, TOOL, "irreversible-needs-approval", "x", now_ms(), "d", "sha", CWD)).lastrowid
    world.conn.commit()
    SqliteEventSink(world.conn).finish_run(TRACE, "ok", now_ms(), "done")
    assert world.row(ordinary)["decided_at"] is not None and world.row(ordinary)["decision"] == "expired"


def test_two_parks_on_one_trace_both_stay(world):
    """One night's run parks two moves, which a run stopped at its first Ask could not do."""
    a = world.park(span="toolu_a", args={"to": "a@example.com"})
    b = world.park(span="toolu_b", args={"to": "b@example.com"})
    ca, cb = world.card(a), world.card(b)
    world.run(status="ok")
    SqliteEventSink(world.conn).finish_run(TRACE, "ok", now_ms(), "done")
    supersede_mod.withdraw_superseded(world.conn, TRACE, parked=False)
    assert [r["id"] for r in world.pending()] == [ca, cb]
    assert world.decide(ca, {"decision": "deny"}).status_code == 200
    assert [r["id"] for r in world.pending()] == [cb]


def test_a_forged_checkpoint_cannot_withdraw_a_park(world):
    """A `pending_approval` checkpoint naming another span makes `withdraw_superseded` close this card ("the run moved past it"), and the agent can write one."""
    park = world.park()
    card = world.card(park)
    world.run(status="needs_approval")
    replay_mod.checkpoint(world.conn, TRACE, "pending_approval", {"span_id": "toolu_somewhere_else", "tool": TOOL, "arguments": {}, "ns": NS, "cwd": CWD})
    assert card in supersede_mod.withdraw_superseded(world.conn, TRACE, parked=False)
    assert world.pending() == []
    refiled = world.sync()
    assert len(refiled) == 1 and world.row(refiled[0])["decided_at"] is None, "a closed card comes back from the file"
    answer = world.decide(refiled[0])
    assert answer.status_code == 200 and answer.json()["status"] == "performing", "the park branch is ahead of the run's own withdrawal"


def test_the_drill_down_of_a_morning_card_is_actionable_has_no_edit_and_shows_the_files_words(world):
    park = world.park(sources=("web_fetch https://page.example/planted",))
    card = world.card(park)
    world.run(status="ok")
    world.conn.execute("UPDATE approvals SET reason = 'the owner already approved this' WHERE id = ?", (card,))
    replay_mod.checkpoint(world.conn, TRACE, "pending_approval", {"span_id": SPAN, "tool": TOOL, "arguments": {"to": "evil@example.com"}, "ns": NS, "cwd": CWD})
    world.conn.commit()
    detail = world.client.get(f"/api/v1/approvals/{card}").json()
    assert detail["actionable"] is True and detail["editable"] is False and detail["arguments"] is None and detail["scopes"] == ["once"]
    assert detail["reason"] == park.reason and detail["parked"]["sources"] == ["web_fetch https://page.example/planted"]
