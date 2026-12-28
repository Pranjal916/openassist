"""The subagent limits come from `config/policy.json`, never from a constant."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.security import rails
from core.settings import store as settings_mod
from tests.subagents.test_subagents import room  # noqa: F401
from tests.doubles import fresh_db

ROOT = Path(__file__).resolve().parent.parent.parent
SHIPPED = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))


def _policy(tmp_path, **overrides) -> Path:
    body = {**SHIPPED, **overrides}
    for key in [k for k, v in overrides.items() if v is ...]:
        del body[key]
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _import_shared(policy: Path) -> subprocess.CompletedProcess:
    """A fresh process, because the limit is read once at import and a reload in this one
    would swap `SpawnRefused` out from under every other test."""
    import os
    env = {**os.environ, "OPENASSIST_POLICY_PATH": str(policy)}
    return subprocess.run(
        [sys.executable, "-c",
         "from core.agent.subagents import tasks; print(tasks.MAX_DEPTH)"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("key", ["max_subagent_depth", "max_subagent_slots"])
@pytest.mark.parametrize("bad", [..., 0, -1, 1.5, "2", True, None])
def test_a_missing_or_invalid_bound_stops_the_process_naming_its_key(tmp_path, key, bad):
    got = _import_shared(_policy(tmp_path, **{key: bad}))
    assert got.returncode != 0, f"{key}={bad!r} was accepted: {got.stdout}"
    assert key in got.stderr, f"the refusal does not name {key}: {got.stderr[-400:]}"


def test_the_shipped_policy_starts_with_todays_values(tmp_path):
    got = _import_shared(_policy(tmp_path))
    assert got.returncode == 0, got.stderr[-400:]
    assert got.stdout.strip() == "1"
    assert (SHIPPED["max_subagent_depth"], SHIPPED["max_subagent_slots"]) == (1, 2)


def test_max_depth_follows_the_policy_value(tmp_path):
    got = _import_shared(_policy(tmp_path, max_subagent_depth=2))
    assert got.returncode == 0, got.stderr[-400:]
    assert got.stdout.strip() == "2", "MAX_DEPTH is not read from max_subagent_depth"


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "openassist.db")
    return c


def _row(conn):
    return next(r for r in settings_mod.describe(conn)["settings"]
                if r["key"] == "subagents.slots")


def test_the_slots_lever_defaults_to_the_shipped_two(conn):
    from core.agent.subagents import slots
    row = _row(conn)
    assert row["default"] == 2 and row["minimum"] == 1 and row["kind"] == "int"
    assert slots.effective_slots(conn) == 2
    assert "inert" not in row


def test_a_setting_above_the_ceiling_is_clamped_and_says_so(conn, tmp_path, monkeypatch):
    from core.agent.subagents import slots
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, max_subagent_slots=2)))
    settings_mod.set_value(conn, "subagents.slots", 5, source="owner")
    assert slots.effective_slots(conn) == 2
    reason = _row(conn).get("inert", "")
    assert "max_subagent_slots" in reason and "2" in reason, reason


def test_a_setting_within_the_ceiling_is_used_and_says_nothing(conn, tmp_path, monkeypatch):
    from core.agent.subagents import slots
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, max_subagent_slots=2)))
    settings_mod.set_value(conn, "subagents.slots", 1, source="owner")
    assert slots.effective_slots(conn) == 1
    assert "inert" not in _row(conn)


def test_a_raised_ceiling_lets_the_stored_setting_through(conn, tmp_path, monkeypatch):
    from core.agent.subagents import slots
    settings_mod.set_value(conn, "subagents.slots", 5, source="owner")
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, max_subagent_slots=8)))
    assert slots.effective_slots(conn) == 5
    assert "inert" not in _row(conn)


def test_the_policy_reader_names_the_key_it_refuses(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_POLICY_PATH",
                       str(_policy(tmp_path, max_subagent_slots=0)))
    with pytest.raises(rails.PolicyKeyError, match="max_subagent_slots"):
        rails.required_positive_int("max_subagent_slots")


def test_the_rooms_gate_follows_the_lever_and_the_ceiling(conn, tmp_path, monkeypatch):
    from core.agent.subagents import slots
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, max_subagent_slots=3)))
    gate = slots.SLOTS
    was = gate.width
    try:
        settings_mod.set_value(conn, "subagents.slots", 9, source="owner")
        slots._follow_the_lever(conn)
        assert gate.width == 3, "the gate is not bounded by the policy ceiling"
        settings_mod.set_value(conn, "subagents.slots", 1, source="owner")
        slots._follow_the_lever(conn)
        assert gate.width == 1, "the gate did not follow the lever down"
    finally:
        gate.resize(was)


def test_begin_and_a_resumed_leg_read_the_lever_before_taking_a_slot(conn, monkeypatch):
    """The width test above calls `_follow_the_lever` itself; this pins that the two places a slot is taken call it."""
    from core.agent.subagents import legs, slots

    class Asked(Exception):
        pass

    def asked(_conn):
        raise Asked

    monkeypatch.setattr(slots, "_follow_the_lever", asked)
    with pytest.raises(Asked):
        slots.begin(conn, "trace-begin")
    monkeypatch.setattr(legs, "is_subagent", lambda _conn, _trace: True)
    with pytest.raises(Asked):
        legs.resumed_leg(conn, "trace-resumed")


def test_the_agent_side_policy_bounds_refuse_an_explicit_zero(tmp_path, monkeypatch):
    for key in ("max_chain_attempt_seconds", "max_reviewer_min_words"):
        monkeypatch.setenv("OPENASSIST_POLICY_PATH",
                           str(_policy(tmp_path, agent={**SHIPPED["agent"], key: 0})))
        with pytest.raises(rails.PolicyKeyError, match=f"agent.{key}"):
            rails.agent_optional_positive_int(key)
        monkeypatch.setenv("OPENASSIST_POLICY_PATH",
                           str(_policy(tmp_path, agent={**SHIPPED["agent"], key: 5})))
        assert rails.agent_optional_positive_int(key) == 5


def test_a_same_size_rewrite_with_identical_stat_fields_is_still_seen(tmp_path, monkeypatch):
    path = _policy(tmp_path, agent={**SHIPPED["agent"], "max_chain_attempt_seconds": 0})
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    with pytest.raises(rails.PolicyKeyError):
        rails.agent_optional_positive_int("max_chain_attempt_seconds")
    stamp = path.stat().st_mtime_ns
    path.write_text(path.read_text(encoding="utf-8").replace(": 0", ": 5"), encoding="utf-8")
    os.utime(path, ns=(stamp, stamp))                    # one coarse tick: mtime ties exactly
    assert rails.agent_optional_positive_int("max_chain_attempt_seconds") == 5


@pytest.mark.parametrize("bad", [True, 1.5, "3", 0, -2, None])
def test_an_agent_limit_that_is_not_a_positive_integer_names_its_path(
        tmp_path, monkeypatch, bad):
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, agent={"k": bad})))
    with pytest.raises(rails.PolicyKeyError, match=r"agent\.k"):
        rails.agent_optional_positive_int("k")


@pytest.mark.parametrize("bad", [[], 5, "x", None])
def test_an_agent_block_that_is_not_an_object_is_refused_naming_agent(
        tmp_path, monkeypatch, bad):
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, agent=bad)))
    with pytest.raises(rails.PolicyKeyError, match="agent"):
        rails.agent_optional_positive_int("max_chain_strikes")


def test_an_absent_agent_block_or_key_reads_as_none(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, agent=...)))
    assert rails.agent_optional_positive_int("max_chain_strikes") is None
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, agent={})))
    assert rails.agent_optional_positive_int("max_chain_strikes") is None


def test_spawn_limit_comes_from_policy(room, tmp_path, monkeypatch):
    """`max_spawned_tasks` in the `agent` block is the most background tasks one turn starts."""
    from core.sessions import store as sessions_mod
    from core.agent.subagents import tasks as subagents
    from tests.doubles import parent_run

    _db, conn, _script = room
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(
        tmp_path, agent={**SHIPPED["agent"], "max_spawned_tasks": 2})))
    rails.forget()
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    for n in range(2):
        subagents.create_row(conn, parent, f"span-{n}", title=f"t{n}")
    with pytest.raises(subagents.SpawnRefused) as refused:
        subagents.create_row(conn, parent, "span-2", title="t2")
    assert refused.value.code == "spawn-limit"
    assert subagents.spawn_limit() == 2

    without = {k: v for k, v in SHIPPED["agent"].items() if k != "max_spawned_tasks"}
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, agent=without)))
    rails.forget()
    assert subagents.spawn_limit() == 4


@pytest.mark.parametrize("read, key", [
    (rails.required_positive_int, "max_subagent_slots"),
])
def test_an_integer_go_cannot_decode_is_refused_as_go_refuses_it(tmp_path, monkeypatch, read, key):
    """The gateway reads these keys into a Go int, which holds nothing from 2**63 up."""
    def policy(value):
        return _policy(tmp_path, **{key: value})

    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy(2**63)))
    with pytest.raises(rails.PolicyKeyError, match=key):
        read(key)
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy(2**63 - 1)))
    assert read(key) == 2**63 - 1


def test_a_resumed_leg_under_a_policy_without_the_ceiling_names_it_and_leaves_the_card(room, tmp_path, monkeypatch):
    """The resume path's half of the removed-key wall (`runbus.launch` ends a first leg naming it)."""
    import asyncio

    from core.agent.loop import resume as resume_mod
    from core.agent.subagents import slots
    from tests.subagents.test_subagents import _conversation, _foreground, _spawn, _status, _wait

    db_path, conn, script = room
    parent, fparent, gparent = _foreground(db_path, script, _conversation(conn), "Q")
    _wait(lambda: _status(conn, parent) == "running", what="the parent to run")
    script.endings["asks"] = "needs_approval"
    child, fchild, _ = _spawn(db_path, conn, script, parent, "asks", hold=False)
    gparent.set()
    fparent.result(timeout=60)
    fchild.result(timeout=60)
    assert _status(conn, child) == "needs_approval"
    gate = slots.SubagentSlots(2, follows_lever=True)
    monkeypatch.setattr(slots, "SLOTS", gate)
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(_policy(tmp_path, max_subagent_slots=...)))
    rails.forget()
    with pytest.raises(rails.PolicyKeyError, match="max_subagent_slots"):
        asyncio.run(resume_mod.resume_run(conn, child))
    resumed = conn.execute("SELECT COALESCE(resumed_count, 0) FROM runs WHERE trace_id = ?", (child,)).fetchone()[0]
    assert (_status(conn, child), resumed, gate.held) == ("needs_approval", 0, 0)
