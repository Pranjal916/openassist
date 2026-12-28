"""The console's patience for a dropped stream comes from the run's own cap."""

from __future__ import annotations

import json
import time

from core.db import migrate as migrations
from tests.doubles import fresh_db
from core.agent.loop import relay as relay_mod
from core.types import now_ms


def _door_db(tmp_path, *, cap):
    path = tmp_path / "door.db"
    conn = fresh_db(path)
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "output, cap_max_wall_s) VALUES (?,?,?,?,?,?,?,?,?)",
        ("t1", "ask", "work", "cheap", "test", now_ms(), "running", "", cap))
    conn.commit()
    conn.close()
    return path


def test_patience_is_the_run_s_own_cap_plus_the_settle_margin(tmp_path):
    assert relay_mod._patience_for_the_run(_door_db(tmp_path, cap=1800), "t1") == 1860.0


def test_patience_floors_at_the_old_constant_without_a_cap(tmp_path):
    db_path = _door_db(tmp_path, cap=None)
    assert relay_mod._patience_for_the_run(db_path, "t1") == 660.0
    assert relay_mod._patience_for_the_run(db_path, "no-such-trace") == 660.0


def test_patience_reads_the_settle_margin_from_the_policy_file(tmp_path, monkeypatch):
    """The margin is `agent.settle_margin_seconds` from the policy file, not a code literal."""
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"agent": {"settle_margin_seconds": 5}}))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy))
    assert relay_mod._patience_for_the_run(_door_db(tmp_path, cap=1800), "t1") == 1805.0


def test_wait_for_an_ending_holds_an_interactive_turn_past_the_old_constant(
        tmp_path, monkeypatch):
    """The agent answers at fake t=700 — past the old 660s give-up, inside the run's own 1800s cap."""
    db_path = _door_db(tmp_path, cap=1800)
    clock = {"now": 0.0, "answered": False}

    def fake_sleep(s):
        clock["now"] += s
        if clock["now"] >= 700.0 and not clock["answered"]:
            clock["answered"] = True
            conn = migrations.connect(db_path)
            conn.execute("UPDATE runs SET status='ok', output='the answer' "
                         "WHERE trace_id='t1'")
            conn.commit()
            conn.close()

    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(time, "sleep", fake_sleep)

    status, output = relay_mod._wait_for_an_ending(db_path, "t1")
    assert status == "ok"
    assert output == "the answer"
