"""The cards a resumed leg's `done` frame carries are the door's read, never the room's (gate 4)."""
from __future__ import annotations

import concurrent.futures

from core.api.v1 import _record_assistant_turn
from core.agent.loop import relay as relay_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import runbus as runbus_mod
from core.security import approvals as approvals_mod, modeverdict
from core.types import now_ms
from core.util import fingerprint as fingerprint_mod
from tests.doubles import fresh_db

TRACE, SPAN, COMMAND = "t-ask-ls-2", "call_ls_2", "ls -la /tmp/another-folder"
ORDINARY = {"decision": "allow", "rule": "allowed", "irreversible": False}


def _paused_on_a_second_ask_card(conn) -> None:
    """An Ask chat's run paused on its second `bash` card, with the sentinel's verdict on the call kept on the row."""
    arguments = {"command": COMMAND}
    sha = fingerprint_mod.input_sha256("bash", arguments, "work", "/workspace")
    verdict = {**ORDINARY, "mac": modeverdict.tag(trace_id=TRACE, span_id=SPAN, tool="bash", content_sha256=sha, **ORDINARY) or ""}
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, mode) VALUES (?,?,?,?,?,?,?,?)",
                 (TRACE, "List the files in the workspace using the shell.", "work", "cheap", "claude_code", now_ms(), "needs_approval", "ask"))
    conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd, "
                 "sentinel_verdict) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (TRACE, SPAN, "work", "bash", "MODE:ask", "Ask mode", now_ms(), COMMAND, sha, "/workspace", modeverdict.encode(verdict)))
    conn.commit()
    replay_mod.checkpoint(conn, TRACE, "pending_approval", {"span_id": SPAN, "tool": "bash", "rule": "MODE:ask", "arguments": arguments,
                                                            "ns": "work", "cwd": "/workspace"})


def test_a_resumed_legs_card_carries_the_doors_password_for_not_the_rooms(tmp_path, monkeypatch):
    db_path = tmp_path / "m.db"
    conn = fresh_db(db_path)
    _paused_on_a_second_ask_card(conn)
    listed = [row for row in approvals_mod.pending_approvals(conn) if row["trace_id"] == TRACE]
    assert [row["password_for"] for row in listed] == [["run"]], "the door's list: Allow once is one tap, the task grant asks"

    # The room's own `done` frame: it could not read the verdict, so its card asked on Allow once too.
    room_card = {**listed[0], "password_for": ["once", "run"]}
    published: list[dict] = []
    monkeypatch.setattr(runbus_mod, "publish_the_end", lambda trace_id, body: published.append(body))
    relay_mod._settle(db_path, TRACE, runbus_mod.THE_END, {"status": "needs_approval", "output": "Paused", "approvals": [room_card]},
                      lambda work_conn, outcome: _record_assistant_turn(work_conn, TRACE, outcome),
                      concurrent.futures.Future())

    (body,) = published
    assert [card["id"] for card in body["approvals"]] == [listed[0]["id"]]
    assert [card["password_for"] for card in body["approvals"]] == [["run"]], "the card the chat draws agrees with the API and the decide"


def test_a_resumed_leg_that_ended_carries_no_card(tmp_path, monkeypatch):
    """A leg that finished waits on nothing: whatever the room's frame listed, the door answers no card."""
    db_path = tmp_path / "m.db"
    conn = fresh_db(db_path)
    _paused_on_a_second_ask_card(conn)
    published: list[dict] = []
    monkeypatch.setattr(runbus_mod, "publish_the_end", lambda trace_id, body: published.append(body))
    relay_mod._settle(db_path, TRACE, runbus_mod.THE_END, {"status": "ok", "output": "Done.", "approvals": [{"id": 1}]},
                      lambda work_conn, outcome: _record_assistant_turn(work_conn, TRACE, outcome),
                      concurrent.futures.Future())

    assert "bookkeeping_error" not in published[0], published[0].get("bookkeeping_error")
    assert published[0]["approvals"] == []
