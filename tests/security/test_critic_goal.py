"""The critic judges a held call against the owner's request, never against the system's line a parent's follow-up turn answers."""

from __future__ import annotations

from core.security import criticgoal
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db, parent_run

SYSTEM_LINE = "(System: the background tasks you started have finished, and their reports are above. Read them together.)"


def test_a_follow_up_turn_and_a_nudge_after_it_are_judged_against_the_owners_request(tmp_path):
    conn = fresh_db(tmp_path / "t.db")
    session = sessions_mod.create(conn, title="c").id
    sessions_mod.append(conn, session, "user", "check the disk usage on every server")
    sessions_mod.append(conn, session, "assistant", "Started two tasks.", trace_id="t-parent", status="ok")
    followed = sessions_mod.append(conn, session, "user", SYSTEM_LINE, kind="followup")
    run = parent_run(conn, session)
    with conn:
        conn.execute("UPDATE runs SET anchor_message_id = ?, raw_prompt = ? WHERE trace_id = ?", (followed.id, SYSTEM_LINE, run))

    assert criticgoal.task_for(conn, run) == "check the disk usage on every server"
    nudge = parent_run(conn, session)
    assert criticgoal.task_for(conn, nudge, "go on") == "check the disk usage on every server (this turn: go on)"


def test_a_turn_is_judged_against_the_owners_earlier_asks_in_the_chat_not_its_newest_message_alone(tmp_path):
    """A newest message such as "restart them please, all of them" names nothing by itself: the reviewer reads the turn before, where the owner named the helpers."""
    conn = fresh_db(tmp_path / "t.db")
    session = sessions_mod.create(conn, title="c").id
    sessions_mod.append(conn, session, "user", "the two research helpers you started are stuck")
    sessions_mod.append(conn, session, "assistant", "Both helpers are waiting.", trace_id="t-0", status="ok")
    newest = sessions_mod.append(conn, session, "user", "restart them please, all of them")
    run = parent_run(conn, session)
    with conn:
        conn.execute("UPDATE runs SET anchor_message_id = ?, raw_prompt = ? WHERE trace_id = ?", (newest.id, newest.content, run))

    task = criticgoal.task_for(conn, run, "restart them please, all of them")
    assert task.startswith("restart them please, all of them"), task
    assert "the two research helpers you started are stuck" in task, task


def test_only_the_last_few_earlier_asks_ride_and_each_is_clipped(tmp_path):
    conn = fresh_db(tmp_path / "t.db")
    session = sessions_mod.create(conn, title="c").id
    for n in range(6):
        sessions_mod.append(conn, session, "user", f"ask number {n} " + "word " * 200)
        sessions_mod.append(conn, session, "assistant", "ok", trace_id=f"t-{n}", status="ok")
    newest = sessions_mod.append(conn, session, "user", "and now the newest ask here")
    run = parent_run(conn, session)
    with conn:
        conn.execute("UPDATE runs SET anchor_message_id = ?, raw_prompt = ? WHERE trace_id = ?", (newest.id, newest.content, run))

    task = criticgoal.task_for(conn, run)
    assert "ask number 5" in task and "ask number 4" in task and "ask number 3" not in task, task
    assert len(task) < len("and now the newest ask here") + 2 * criticgoal.EARLIER_CHARS + 80


def test_a_one_message_chat_is_judged_against_that_message_alone(tmp_path):
    conn = fresh_db(tmp_path / "t.db")
    session = sessions_mod.create(conn, title="c").id
    newest = sessions_mod.append(conn, session, "user", "clear out the tmp scratch folder")
    run = parent_run(conn, session)
    with conn:
        conn.execute("UPDATE runs SET anchor_message_id = ?, raw_prompt = ? WHERE trace_id = ?", (newest.id, newest.content, run))
    assert criticgoal.task_for(conn, run) == "clear out the tmp scratch folder"


def test_a_task_with_no_conversation_and_a_short_prompt_is_judged_against_its_compiled_goal(tmp_path):
    """A scheduled task's prompt "morning brief" is a nudge's length; its compiled goal says what the task is for."""
    conn = fresh_db(tmp_path / "t.db")
    session = sessions_mod.create(conn, title="c").id
    run = parent_run(conn, session)
    goal = "read the three news sites and the calendar and write the morning brief"
    with conn:
        conn.execute("UPDATE runs SET conversation_id = NULL, raw_prompt = ?, compiled_spec = ? WHERE trace_id = ?",
                     ("morning brief", f'{{"goal": "{goal}"}}', run))
    assert criticgoal.task_for(conn, run) == goal
    with conn:
        conn.execute("UPDATE runs SET raw_prompt = ? WHERE trace_id = ?", ("check the disk usage on every server", run))
    assert criticgoal.task_for(conn, run) == "check the disk usage on every server", "a prompt that says enough is judged as itself"
