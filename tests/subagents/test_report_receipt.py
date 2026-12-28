"""A background task's report is vouched for by its DELIVERY, not by the sessions store."""

from __future__ import annotations

import sqlite3

import pytest

from core.security import provenance
from core.sessions import store as sessions_mod
from core.agent.subagents import delivery as delivery_mod
from tests.doubles import fresh_db

TRACE = "task-1"
REPORT = "Background · kettle descaling · ok\n\nCitric acid is the usual method."


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "t.db"
    conn = fresh_db(path)
    session = sessions_mod.create(conn, title="t")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, title, conversation_id) VALUES (?, 't', 'memory', 'auto', '', 1, 'ok', 'kettle descaling', ?)", (TRACE, session.id))
    conn.commit()
    yield conn, session.id, path
    conn.close()


@pytest.fixture
def asked(monkeypatch):
    """The receipts asked for, by `(message id, session, trace, text)`; none is minted."""
    calls: list[tuple] = []
    monkeypatch.setattr(provenance, "stamp_report", lambda _conn, mid, session, trace, text: calls.append((mid, session, trace, text)))
    return calls


def test_the_sessions_store_asks_the_sentinel_for_nothing_when_it_writes_a_report(home, asked, monkeypatch):
    conn, session, _ = home
    monkeypatch.setattr(provenance, "mint", lambda *_a, **_k: pytest.fail("the store asked the sentinel for a receipt"))
    sessions_mod.append(conn, session, "assistant", REPORT, trace_id=TRACE, status="ok", kind="subagent", leg=0)
    assert asked == []


def test_the_delivery_asks_for_the_receipt_after_the_row_has_committed_and_with_no_lock_held(home, monkeypatch):
    conn, session, path = home
    seen: dict = {}

    def stamp(on, message_id, session_id, trace_id, text):
        seen.update(in_transaction=on.in_transaction, visible=sqlite3.connect(path).execute("SELECT content FROM messages WHERE id = ?", (message_id,)).fetchone(),
                    asked=(session_id, trace_id, text))

    monkeypatch.setattr(provenance, "stamp_report", stamp)
    assert delivery_mod._append_once(conn, session, TRACE, 0, REPORT, status="ok", anchor=None, seen="ok") is True
    assert seen == {"in_transaction": False, "visible": (REPORT,), "asked": (session, TRACE, REPORT)}


def test_a_sentinel_that_cannot_be_asked_leaves_the_report_written_with_no_receipt(home, monkeypatch):
    conn, session, _ = home

    def down(*_a, **_k):
        raise OSError("the sentinel is down")

    monkeypatch.setattr(provenance, "stamp_report", down)
    assert delivery_mod._append_once(conn, session, TRACE, 0, REPORT, status="ok", anchor=None, seen="ok") is True
    row = conn.execute("SELECT content, origin FROM messages WHERE trace_id = ?", (TRACE,)).fetchone()
    assert (row["content"], row["origin"]) == (REPORT, None)


def test_a_report_already_delivered_is_not_stamped_again(home, asked):
    conn, session, _ = home
    assert delivery_mod._append_once(conn, session, TRACE, 0, REPORT, status="ok", anchor=None, seen="ok") is True
    assert delivery_mod._append_once(conn, session, TRACE, 0, REPORT, status="ok", anchor=None, seen="ok") is False
    assert len(asked) == 1


@pytest.fixture
def sentinel_says(monkeypatch):
    """The sentinel as the console's standing bearer reaches it: `mint` answers with a receipt over what it is asked, or None where `down` is set. Every question is kept."""
    asked: list[tuple] = []
    state: dict = {"down": False, "refuse": set()}
    monkeypatch.setattr(provenance.gateway_client, "_standing_bearer", lambda: "standing")

    def mint(session_id, trace_id, seq, kind, source, text, **_k):
        asked.append((session_id, trace_id, seq, kind, source, text))
        if state["down"]:
            return None
        if seq in state["refuse"]:
            if _k.get("strict"):
                raise provenance.Refused("HTTP 400")
            return None
        return {"kind": kind, "source": source, "receipt": f"receipt-{seq}", "trace": trace_id, "seq": seq}

    monkeypatch.setattr(provenance, "mint", mint)
    return asked, state


def _unstamped_report(conn, session, trace=TRACE, **kwargs):
    row = sessions_mod.append(conn, session, "assistant", REPORT, trace_id=trace, status="ok", kind="subagent", leg=kwargs.pop("leg", 0), **kwargs)
    assert conn.execute("SELECT origin FROM messages WHERE id = ?", (row.id,)).fetchone()[0] is None
    return row


def test_a_report_written_while_the_sentinel_was_down_is_stamped_at_the_next_start_and_only_once(home, sentinel_says):
    conn, session, _ = home
    asked, _ = sentinel_says
    row = _unstamped_report(conn, session)
    assert provenance.stamp_reports(conn) == 1
    stored = provenance.parse(conn.execute("SELECT origin FROM messages WHERE id = ?", (row.id,)).fetchone()[0])
    assert stored == {"kind": "child", "source": "kettle descaling", "receipt": f"receipt-{row.id}", "trace": TRACE, "seq": row.id}, "it names the task and is bound to the row"
    assert asked == [(session, TRACE, row.id, "child", "kettle descaling", REPORT)]
    assert provenance.stamp_reports(conn) == 0 and len(asked) == 1, "a stamped report is not asked about again"


def test_the_start_stamps_only_task_reports_that_name_a_run_of_their_conversation_and_never_an_owner_row_or_an_answer(home, sentinel_says):
    conn, session, _ = home
    asked, _ = sentinel_says
    other = sessions_mod.create(conn, title="other").id
    sessions_mod.append(conn, session, "user", "an owner row nobody stamped")
    sessions_mod.append(conn, session, "assistant", "an ordinary answer", trace_id=TRACE, status="ok")
    _unstamped_report(conn, session, trace="task-with-no-run", leg=0)
    _unstamped_report(conn, other, trace=TRACE, leg=1)                       # wears the task of another conversation
    assert provenance.stamp_reports(conn) == 0 and asked == []


def test_a_sentinel_that_is_down_is_asked_once_not_once_per_report_and_the_reports_stay_as_they_were(home, sentinel_says):
    conn, session, _ = home
    asked, state = sentinel_says
    state["down"] = True
    for leg in range(3):
        _unstamped_report(conn, session, leg=leg)
    assert provenance.stamp_reports(conn) == 0
    assert len(asked) == 1
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE kind = 'subagent' AND origin IS NULL").fetchone()[0] == 3
    state["down"] = False
    assert provenance.stamp_reports(conn) == 3, "the next start finishes it"


def test_a_report_the_sentinel_refuses_is_skipped_and_the_ones_after_it_are_stamped_at_every_start(home, sentinel_says):
    conn, session, _ = home
    asked, state = sentinel_says
    rows = [_unstamped_report(conn, session, leg=leg) for leg in range(3)]
    state["refuse"] = {rows[0].id}
    assert provenance.stamp_reports(conn) == 2, "the row the sentinel refuses does not hold back the two behind it"
    stamped = [conn.execute("SELECT origin FROM messages WHERE id = ?", (r.id,)).fetchone()[0] for r in rows]
    assert stamped[0] is None and all(stamped[1:])
    assert provenance.stamp_reports(conn) == 0 and [a[2] for a in asked].count(rows[0].id) == 2, "it is asked again at the next start and only that row is"


def test_a_start_that_the_sentinel_refuses_every_report_of_logs_one_line_and_not_one_per_row(home, sentinel_says, caplog):
    """A 400 for the console's own mistake is the same answer for every row, so the walk still goes on (a later row may be fine) and the log says it once per start."""
    conn, session, _ = home
    asked, state = sentinel_says
    rows = [_unstamped_report(conn, session, leg=leg) for leg in range(5)]
    state["refuse"] = {r.id for r in rows}
    with caplog.at_level("WARNING", logger=provenance.logger.name):
        assert provenance.stamp_reports(conn) == 0
    refusals = [r for r in caplog.records if "refused a receipt" in r.getMessage()]
    assert len(refusals) == 1, [r.getMessage() for r in refusals]
    said = refusals[0].getMessage()
    assert "5 task report rows" in said and f"row {rows[0].id}" in said and "HTTP 400" in said, said
    assert len(asked) == 5, "every row was still asked, so one that would be stamped is not held back"


def test_a_sentinel_that_cannot_be_asked_still_ends_the_walk_after_a_row_it_refused_earlier_in_it(home, sentinel_says):
    conn, session, _ = home
    asked, state = sentinel_says
    rows = [_unstamped_report(conn, session, leg=leg) for leg in range(4)]
    state["refuse"] = {rows[0].id}
    state["down"] = True
    assert provenance.stamp_reports(conn) == 0
    assert len(asked) == 1, "a sentinel that is down is not read as one that refused: one question, not one per report"


def test_mint_tells_a_refusal_of_its_request_only_to_a_caller_who_asks(monkeypatch):
    monkeypatch.setattr(provenance.gateway_client, "_standing_bearer", lambda: "standing")
    for status, refused in ((400, True), (413, True), (422, True), (401, False), (403, False), (404, False), (500, False), (503, False), (0, False)):
        monkeypatch.setattr(provenance.turn_mod, "post_status", lambda *_a, _s=status, **_k: (_s, {"error": "no"}))
        assert provenance.mint("s", "t", 1, "child", "x", "words") is None, status
        if refused:
            with pytest.raises(provenance.Refused):
                provenance.mint("s", "t", 1, "child", "x", "words", strict=True)
        else:
            assert provenance.mint("s", "t", 1, "child", "x", "words", strict=True) is None, status
    monkeypatch.setattr(provenance.turn_mod, "post_status", lambda *_a, **_k: (200, {"enforced": False}))
    assert provenance.mint("s", "t", 1, "child", "x", "words", strict=True) is None, "a deployment with no key refuses nothing: every row would get the same no"


def test_with_no_standing_bearer_nothing_is_asked(home, monkeypatch):
    conn, session, _ = home
    monkeypatch.setattr(provenance.gateway_client, "_standing_bearer", lambda: "")
    monkeypatch.setattr(provenance, "mint", lambda *_a, **_k: pytest.fail("asked a sentinel that is not configured"))
    _unstamped_report(conn, session)
    assert provenance.stamp_reports(conn) == 0


def test_every_start_stamps_the_reports_it_owes(home, sentinel_says, monkeypatch, capsys):
    from core.cli import _sweep_on_start

    conn, session, path = home
    row = _unstamped_report(conn, session)
    conn.commit()
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(path.parent))
    monkeypatch.setenv("OPENASSIST_DB", str(path))
    monkeypatch.setattr(provenance, "backfill", lambda _conn: 0)
    _sweep_on_start()
    assert provenance.parse(conn.execute("SELECT origin FROM messages WHERE id = ?", (row.id,)).fetchone()[0])["receipt"] == f"receipt-{row.id}"
    assert "stamped 1 task report(s) the sentinel had not been asked about" in capsys.readouterr().out


STOPPED = "Stopped by you while it was waiting; nothing it was waiting to do has run."


def test_a_stopped_tasks_card_is_receipted_over_the_words_it_now_holds_and_an_answer_keeps_its_own(home, sentinel_says):
    """The card kept the receipt of the words it was written with."""
    conn, session, _ = home
    asked, _ = sentinel_says
    card = sessions_mod.append(conn, session, "assistant", "Paused: web_search needs your approval.", trace_id=TRACE, status="needs_approval", kind="subagent", leg=0)
    provenance.stamp_report(conn, card.id, session, TRACE, "Paused: web_search needs your approval.")
    other = sessions_mod.append(conn, session, "assistant", "an answer", trace_id="turn-9", status="ok")
    conn.execute("UPDATE messages SET origin = ? WHERE id = ?", ('{"receipt": "kept"}', other.id))
    conn.commit()
    asked.clear()

    assert sessions_mod.settle_turn(conn, TRACE, STOPPED, "cancelled") is True
    content, origin = conn.execute("SELECT content, origin FROM messages WHERE id = ?", (card.id,)).fetchone()
    assert content == STOPPED
    assert asked == [(session, TRACE, card.id, "child", "kettle descaling", STOPPED)], "the receipt is asked over the stop line"
    assert provenance.parse(origin)["receipt"] == f"receipt-{card.id}"
    assert conn.execute("SELECT origin FROM messages WHERE id = ?", (other.id,)).fetchone()[0] == '{"receipt": "kept"}'


def test_a_rewritten_card_the_sentinel_cannot_receipt_now_is_left_for_the_next_start_never_with_the_old_receipt(home, sentinel_says):
    conn, session, _ = home
    asked, state = sentinel_says
    card = sessions_mod.append(conn, session, "assistant", "Paused.", trace_id=TRACE, status="needs_approval", kind="subagent", leg=0)
    provenance.stamp_report(conn, card.id, session, TRACE, "Paused.")
    state["down"] = True
    assert sessions_mod.settle_turn(conn, TRACE, STOPPED, "cancelled") is True
    assert conn.execute("SELECT origin FROM messages WHERE id = ?", (card.id,)).fetchone()[0] is None
    state["down"] = False
    assert provenance.stamp_reports(conn) == 1
    assert asked[-1] == (session, TRACE, card.id, "child", "kettle descaling", STOPPED)
