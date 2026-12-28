"""A shown action is keyed by (span_id, trace_id): a reused call id keeps both runs' cards."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from core.security import approvals as approval_card, previews
from core.security import approval_queue
from core.types import now_ms
from tests.doubles import fresh_db

SCHEMA = Path(__file__).resolve().parents[2] / "core" / "db" / "schema"


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "t.db")
    return c


def _preview(action):
    return {"kind": "tool_call", "ns": "work", "tool": "Bash", "action": action}


def _approval(conn, trace, span="0", *, decided=True):
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, decided_at, decision) VALUES (?,?,'work','Bash','irreversible-needs-approval',"
        "'held',?,?,?,?)",
        (trace, span, now_ms(), "ls", now_ms() if decided else None,
         "approved" if decided else None))
    conn.commit()
    return int(cur.lastrowid)


def test_both_runs_previews_on_one_span_read_back_by_their_own_trace(conn):
    previews.record_preview(conn, span_id="0", trace_id="run-a", preview=_preview("cat a"))
    previews.record_preview(conn, span_id="0", trace_id="run-b", preview=_preview("rm b"))
    assert previews.preview_for(conn, "0", "run-a")["action"] == "cat a"
    assert previews.preview_for(conn, "0", "run-b")["action"] == "rm b"


def test_recording_the_same_run_again_still_replaces_its_own_row(conn):
    previews.record_preview(conn, span_id="0", trace_id="run-a", preview=_preview("old"))
    previews.record_preview(conn, span_id="0", trace_id="run-a", preview=_preview("new"))
    assert previews.preview_for(conn, "0", "run-a")["action"] == "new"
    assert conn.execute("SELECT COUNT(*) FROM approval_previews").fetchone()[0] == 1


def test_control_the_old_key_loses_the_earlier_run(tmp_path):
    """The wall measures something: on 034's table alone, run B erases run A."""
    old = sqlite3.connect(tmp_path / "old.db")
    old.executescript((SCHEMA / "034_approval_previews.sql").read_text())
    for trace in ("run-a", "run-b"):
        old.execute("INSERT OR REPLACE INTO approval_previews (span_id, trace_id, kind, ns, "
                    "diff, created_ms) VALUES ('0', ?, 'tool_call', 'work', '', 1)", (trace,))
    assert old.execute("SELECT trace_id FROM approval_previews WHERE span_id = '0'"
                       ).fetchall() == [("run-b",)]


def test_the_migration_keeps_the_rows_it_found(tmp_path):
    c = sqlite3.connect(tmp_path / "m.db")
    c.executescript((SCHEMA / "034_approval_previews.sql").read_text())
    for column in ("tool", "action", "arguments", "preview_mac"):   # 050, 058, 087
        c.execute(f"ALTER TABLE approval_previews ADD COLUMN {column} TEXT")
    c.execute("INSERT INTO approval_previews (span_id, trace_id, kind, ns, diff, created_ms, "
              "action, preview_mac) VALUES ('s', 't', 'tool_call', 'work', 'd', 5, 'act', 'mac')")
    c.executescript((SCHEMA / "106_approval_previews_by_run.sql").read_text())
    assert c.execute("SELECT span_id, trace_id, created_ms, action, preview_mac "
                     "FROM approval_previews").fetchall() == [("s", "t", 5, "act", "mac")]


def test_a_trace_less_approval_row_names_no_span(conn):
    """The events lookup has no span-only branch: another run's event is not this row's."""
    conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, ns, status) "
                 "VALUES ('run-x', '0', ?, 'tool_call', 'Bash', 'work', 'needs_approval')",
                 (now_ms(),))
    conn.commit()
    bare = approval_card.approval_detail(conn, _approval(conn, ""))
    assert bare["span"] is None and bare["preview"] is None
    # Control: the same span under a row that carries its trace finds its event.
    traced = approval_card.approval_detail(conn, _approval(conn, "run-x"))
    assert traced["span"]["trace_id"] == "run-x"


def _sentence(conn, approval_id):
    rows = approval_queue.decided_approvals(conn)[0]
    return next(r for r in rows if r["id"] == approval_id)["sentence"]


def test_history_sentence_never_carries_another_runs_action(conn):
    a = _approval(conn, "run-a")
    previews.record_preview(conn, span_id="0", trace_id="run-b",
                            preview=_preview("rm -rf ~/notes"))
    assert "rm -rf ~/notes" not in (_sentence(conn, a) or "")
    # Run A's own stored preview carries no arguments to fingerprint, so the decision cannot vouch for it and the row keeps
    # the per-rule sentence; a preview the decision binds headlines its row (`test_decided_card.py`).
    previews.record_preview(conn, span_id="0", trace_id="run-a",
                            preview=_preview("cat notes/safe.txt"))
    assert "cat notes/safe.txt" not in _sentence(conn, a)
    assert "rm -rf ~/notes" not in _sentence(conn, a)
