"""The divider a summary pass leaves in the thread ("Receipt per answer" in the LLD)."""

from __future__ import annotations

import dataclasses
import json

from core.compaction.adapters import thread as thread_mod
from core.compaction.domain.record import CompactionRecord
from core.sessions import store as sessions_mod
from tests.compaction.fakes import ask, conversation, talk
from tests.doubles import fresh_db


def test_a_summary_record_carries_the_checkpoint_it_wrote_and_a_clear_record_none():
    summarised, _ = ask(talk(24, 3_000))
    assert summarised.record.rung == "summary" and "## Objective" in summarised.record.summary
    cleared, _ = ask(conversation(60, 2_000))
    assert cleared.record.rung == "clear" and cleared.record.summary == ""


def _record(**kw) -> str:
    base = dict(rung="summary", outcome="summarised", caller="auto", trigger=100, window=1_000, basis="measured", before=90, after=40, freed=50, summary="## Objective\nthe invoices")
    return json.dumps(dataclasses.asdict(CompactionRecord(**{**base, **kw})))


def _run_with_passes(conn, *records: str):
    session = sessions_mod.create(conn, title="long chat").id
    asked = sessions_mod.append(conn, session, "user", "do the work")
    conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES ('t-1', ?, 1, 'x', 'memory', 'mid', 'ollama', 'ok')", (session,))
    for n, record in enumerate(records):
        conn.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, 't-1', ?)", (f"s-{n}", record))
    conn.commit()
    answered = sessions_mod.append(conn, session, "assistant", "done", trace_id="t-1", status="ok")
    return session, asked, answered


def test_each_summary_pass_of_a_turn_leaves_one_divider_after_its_answer_and_a_clear_pass_leaves_none(tmp_path):
    conn = fresh_db(tmp_path / "x.db")
    session, _, answered = _run_with_passes(conn, _record(), _record(rung="clear", outcome="cleared", summary=""), _record(summary="## Objective\nthe invoices, later"))
    assert thread_mod.divide(conn, session, "t-1") == 2
    rows = [m for m in sessions_mod.messages_of(conn, session) if m.kind == "compaction"]
    assert [m.content for m in rows] == ["## Objective\nthe invoices", "## Objective\nthe invoices, later"]
    assert all(m.role == "assistant" and m.trace_id == "t-1" for m in rows)
    order = [m.id for m in sessions_mod.messages_of(conn, session)]
    assert order.index(answered.id) < order.index(rows[0].id), "after the answer: the question's own answer is still its child"


def test_a_turn_that_is_read_again_is_not_given_its_dividers_twice(tmp_path):
    conn = fresh_db(tmp_path / "x.db")
    session, _, _ = _run_with_passes(conn, _record())
    assert thread_mod.divide(conn, session, "t-1") == 1
    assert thread_mod.divide(conn, session, "t-1") == 0
    assert len([m for m in sessions_mod.messages_of(conn, session) if m.kind == "compaction"]) == 1


def test_a_turn_with_no_pass_and_a_pass_with_no_words_write_nothing(tmp_path):
    conn = fresh_db(tmp_path / "x.db")
    session, _, _ = _run_with_passes(conn, _record(summary=""))
    assert thread_mod.divide(conn, session, "t-1") == 0 and thread_mod.divide(conn, session, "no-such-run") == 0
