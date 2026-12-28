"""Whether a conversation is DOING anything, and which of the four things it is."""

from __future__ import annotations

import pytest

from core.runs import inflight as mod
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db


@pytest.fixture()
def db(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _run(conn, trace: str, session: str, *, adapter: str = "claude_code",
         status: str = "running") -> None:
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "conversation_id) VALUES (?,?,?,?,?,?,?,?)",
        (trace, "ask", "personal", "mid", adapter, 1, status, session))
    conn.commit()


_SPAN = iter(range(1, 10_000))


def _call(conn, trace: str, on_machine: int | None, *, provider: str = "ollama-local",
          model: str = "qwen2.5:7b", status: str = "ok") -> None:
    """A model call the run recorded: `on_machine` is what the admission gate measured (1 stayed, 0 left, None nobody recorded it)."""
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, provider, model, status, on_machine) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (trace, f"s{next(_SPAN)}", "model_call", 2, provider, model, status, on_machine))
    conn.commit()


def test_a_conversation_at_rest_has_no_key_at_all(db):
    """Absent, not "idle"."""
    one = sessions_mod.create(db)
    assert mod.live_by_session(db, [one.id]) == {}
    assert mod.live_by_session(db, []) == {}
    assert mod.live_by_session(db, ["no-such-conversation"]) == {}


def test_the_lane_comes_off_what_the_calls_recorded(db):
    one = sessions_mod.create(db)
    _run(db, "t1", one.id, adapter="provider:openrouter")
    _call(db, "t1", 1)
    assert mod.live_by_session(db, [one.id]) == {one.id: "local"}, "the adapter's name decides nothing: the call stayed"

    _call(db, "t1", 0, provider="openrouter", model="some-model")
    assert mod.live_by_session(db, [one.id]) == {one.id: "cloud"}, "one call that left makes the turn Cloud"


def test_a_cloud_call_through_a_local_looking_name_is_cloud(db):
    """`ollama-local` can be re-pointed at another host through its approval card."""
    one = sessions_mod.create(db)
    _run(db, "t1", one.id, adapter="provider:ollama-local")
    _call(db, "t1", 0, provider="ollama-local", model="qwen2.5:7b")
    assert mod.live_by_session(db, [one.id]) == {one.id: "cloud"}
    got = mod.live_run(db, one.id)
    assert got is not None and got["state"] == "cloud"


def test_a_turn_no_call_has_spoken_for_is_running_and_never_local(db):
    """NULL is nobody recorded it, which is not Stayed: a name that looks local, no call yet."""
    one = sessions_mod.create(db)
    _run(db, "t1", one.id, adapter="provider:ollama-local")
    assert mod.live_by_session(db, [one.id]) == {one.id: "running"}
    got = mod.live_run(db, one.id)
    assert got is not None and got["state"] == "running"

    _call(db, "t1", None)
    assert mod.live_by_session(db, [one.id]) == {one.id: "running"}

    _call(db, "t1", 1)
    assert mod.live_by_session(db, [one.id]) == {one.id: "running"}, "Local needs EVERY call to have recorded that it stayed"


def test_a_live_run_names_the_question_it_was_started_for(db):
    """`asked_id` is the question's own row (`runs.anchor_message_id`)."""
    one = sessions_mod.create(db)
    _run(db, "t1", one.id)
    assert mod.live_run(db, one.id)["asked_id"] is None, "a run no question is recorded for"
    db.execute("UPDATE runs SET anchor_message_id = 4 WHERE trace_id = 't1'")
    db.commit()
    assert mod.live_run(db, one.id)["asked_id"] == 4


def test_a_paused_run_names_its_question_the_same_way(db):
    """One key, one meaning: a held run's `asked_id` is the question it was started for too, read off the run and not from where its pause row sits in the thread."""
    one = sessions_mod.create(db)
    asked = sessions_mod.append(db, one.id, "user", "delete the drafts")
    sessions_mod.append(db, one.id, "assistant", "Paused: needs your tap.", trace_id="t1", status="needs_approval")
    _run(db, "t1", one.id, status="needs_approval")
    db.execute("UPDATE runs SET anchor_message_id = ? WHERE trace_id = 't1'", (asked.id,))
    db.commit()
    assert mod.live_run(db, one.id)["asked_id"] == asked.id


def test_a_finished_run_stops_being_live(db):
    one = sessions_mod.create(db)
    _run(db, "t1", one.id)
    db.execute("UPDATE runs SET status = 'ok', ended_ts = 2")
    db.commit()
    assert mod.live_by_session(db, [one.id]) == {}


def test_a_run_the_reaper_closed_is_not_still_going(db):
    """`status = 'running'` rather than `ended_ts IS NULL`, and this is the difference."""
    one = sessions_mod.create(db)
    _run(db, "t1", one.id, status="abandoned")
    db.execute("UPDATE runs SET ended_ts = NULL")
    db.commit()
    assert mod.live_by_session(db, [one.id]) == {}


@pytest.mark.parametrize("status", mod.PAUSED_STATUSES)
def test_all_four_ways_of_stopping_to_ask_are_the_same_state(db, status: str):
    """Named as a SET, because CH1 shipped a regression from naming one of them alone."""
    one = sessions_mod.create(db)
    sessions_mod.append(db, one.id, "user", "do the thing")
    sessions_mod.append(db, one.id, "assistant", "Paused.", trace_id="t1", status=status)
    assert mod.live_by_session(db, [one.id]) == {one.id: "paused"}


def test_an_approved_pause_stops_being_a_pause_when_its_own_run_answers(db):
    """**THE SHAPE A LIVE INSTALL CAN REACH.** The bubble stays; the answer arrives beside it."""
    one = sessions_mod.create(db)
    sessions_mod.append(db, one.id, "user", "delete the drafts")
    sessions_mod.append(db, one.id, "assistant", "Paused: needs your tap.",
                        trace_id="t1", status="needs_approval")
    assert mod.live_by_session(db, [one.id]) == {one.id: "paused"}

    sessions_mod.append(db, one.id, "assistant", "Deleted. Eleven notes.",
                        trace_id="t1", status="ok")
    assert mod.live_by_session(db, [one.id]) == {}


def test_a_LATER_conversation_turn_does_not_settle_an_EARLIER_pause(db):
    """The rule is same-trace, not same-conversation, and the difference is a real pause."""
    one = sessions_mod.create(db)
    sessions_mod.append(db, one.id, "user", "delete the drafts")
    sessions_mod.append(db, one.id, "assistant", "Paused: needs your tap.",
                        trace_id="held", status="needs_approval")
    sessions_mod.append(db, one.id, "user", "never mind, what time is it")
    sessions_mod.append(db, one.id, "assistant", "Just gone six.",
                        trace_id="other", status="ok")

    assert mod.live_by_session(db, [one.id]) == {one.id: "paused"}


def test_a_tool_row_does_not_settle_a_pause_on_the_detail_screen(db):
    """`live_run`'s NOT EXISTS reads the same settled-assistant rule as the rail."""
    one = sessions_mod.create(db)
    sessions_mod.append(db, one.id, "user", "delete the drafts")
    sessions_mod.append(db, one.id, "assistant", "Paused: needs your tap.",
                        trace_id="t1", status="needs_approval")
    sessions_mod.append(db, one.id, "tool", "the drafts the grant would touch",
                        trace_id="t1")
    assert mod.live_by_session(db, [one.id]) == {one.id: "paused"}
    got = mod.live_run(db, one.id)
    assert got is not None and got["state"] == "paused" and got["why"] == "needs_approval", 'a tool row settles nothing'

    sessions_mod.append(db, one.id, "assistant", "Deleted. Eleven notes.",
                        trace_id="t1", status="ok")
    assert mod.live_by_session(db, [one.id]) == {}
    assert mod.live_run(db, one.id) is None


def test_a_run_in_flight_outranks_a_pause_the_conversation_moved_past(db):
    one = sessions_mod.create(db)
    sessions_mod.append(db, one.id, "assistant", "Paused.", trace_id="held",
                        status="needs_approval")
    _run(db, "now", one.id, adapter="provider:ollama-local")
    _call(db, "now", 1)
    assert mod.live_by_session(db, [one.id]) == {one.id: "local"}, 'a row can only wear one state'


def test_two_conversations_do_not_pour_into_each_other(db):
    a, b = sessions_mod.create(db), sessions_mod.create(db)
    _run(db, "t1", a.id, adapter="provider:ollama-local")
    _call(db, "t1", 1)
    sessions_mod.append(db, b.id, "assistant", "Paused.", trace_id="t2",
                        status="needs_approval")
    assert mod.live_by_session(db, [a.id, b.id]) == {a.id: "local", b.id: "paused"}


def test_a_conversation_not_asked_about_is_not_answered_about(db):
    """The ids bound both queries."""
    a, b = sessions_mod.create(db), sessions_mod.create(db)
    _run(db, "t1", a.id)
    _run(db, "t2", b.id)
    _call(db, "t1", 0, provider="openrouter")
    assert mod.live_by_session(db, [a.id]) == {a.id: "cloud"}


def test_the_pause_vocabulary_is_the_one_the_browser_uses():
    """One list, two languages."""
    from pathlib import Path

    # The one client list is `kernel/lib/parked.ts`, which the thread merge, the run page and the activity stream all read.
    chat = Path("frontend/src/kernel/lib/parked.ts").read_text(encoding="utf-8")
    for status in mod.PAUSED_STATUSES:
        assert f'"{status}"' in chat, f'`{status}` is a pause on the server and not on the client'


# THE ENDPOINT, not `listing`.

@pytest.fixture()
def client(tmp_path_factory):
    from fastapi.testclient import TestClient

    from core.api import create_app

    path = tmp_path_factory.mktemp("inflight-wire") / "openassist.db"
    conn = fresh_db(path)
    for sid, title in (("running", "how many notes are in the work brain"),
                       ("held", "delete the drafts i marked"),
                       ("quiet", "what the ledger's two columns mean")):
        sessions_mod.create(conn, session_id=sid, title=title)
        sessions_mod.append(conn, sid, "user", title)
    _run(conn, "t-run", "running", adapter="provider:ollama-local")
    _call(conn, "t-run", 1)
    sessions_mod.append(conn, "held", "assistant", "Paused: needs your tap.",
                        trace_id="t-held", status="needs_approval")
    conn.close()
    return TestClient(create_app(path))


def test_the_rail_is_told_what_each_conversation_is_doing(client):
    rows = {r["id"]: r["live"] for r in client.get("/api/v1/sessions?spoken_in=true").json()}
    assert rows == {"running": "local", "held": "paused", "quiet": None}, rows


def test_a_run_starting_moves_the_revision_the_rail_watches(tmp_path):
    """Without this the mark is drawn once and then stops being true."""
    from core.views import reads as reads_mod

    conn = fresh_db(tmp_path / "openassist.db")
    one = sessions_mod.create(conn)
    before = reads_mod.revisions(conn)["sessions"]

    _run(conn, "t1", one.id)
    started = reads_mod.revisions(conn)["sessions"]
    assert started != before, 'a run started and the conversations resource did not notice'

    conn.execute("UPDATE runs SET status = 'ok', ended_ts = 2")
    conn.commit()
    # Compared against the string that was live WHILE it ran, not against every string ever seen.
    assert reads_mod.revisions(conn)["sessions"] != started, 'a run ENDING has to move it too'
    conn.close()
