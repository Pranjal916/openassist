"""A background task's limits come from the `agent` block of `config/policy.json`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
SHIPPED = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))

KEYS = ("max_report_defer_seconds", "catch_up_window_ms", "follower_patience_seconds",
        "max_task_tokens", "max_task_tool_calls", "max_task_wall_clock_seconds",
        "max_task_wait_seconds")


def _policy(tmp_path, **agent) -> Path:
    block = dict(SHIPPED["agent"])
    for key, value in agent.items():
        if value is ...:
            del block[key]
        else:
            block[key] = value
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({**SHIPPED, "agent": block}), encoding="utf-8")
    return path


def _run(policy: Path, code: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "OPENASSIST_POLICY_PATH": str(policy)}
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


def _answer(policy: Path, code: str) -> dict:
    got = _run(policy, code)
    assert got.returncode == 0, got.stderr[-600:]
    return json.loads(got.stdout.strip().splitlines()[-1])


IMPORT = "from core.agent.subagents import tasks\n"

CONSTANTS = IMPORT + """
import json
from core.agent.subagents import _shared
print(json.dumps({
    "caps": [tasks.CAPS.max_tokens, tasks.CAPS.max_tool_calls, tasks.CAPS.max_wall_clock_s],
    "defer": tasks.DEFER_CAP_S, "wait": tasks.WAIT_BUDGET_S,
    "patience": _shared._FOLLOWER_PATIENCE_S, "catch_up": _shared._CATCH_UP_MS}))
"""

REQUEST = IMPORT + """
import json
from types import SimpleNamespace
from core.agent.subagents import spawn
request = spawn.request_for(spawn.SubagentSpec(task="t", title="t"), SimpleNamespace(),
                            SimpleNamespace(role="work"), trace_id="x")
c = request.caps
print(json.dumps({"caps": [c.max_tokens, c.max_tool_calls, c.max_wall_clock_s],
                  "wait": request.wait_budget_s}))
"""

DEFER = IMPORT + """
import json, time
from core.agent.subagents import delivery
delivery.foreground_busy = lambda conn, conversation: True
started = time.monotonic()
delivery._wait_out_the_foreground(None, "c")
print(json.dumps({"waited": time.monotonic() - started}))
"""


def test_the_shipped_policy_reproduces_todays_numbers_byte_for_byte(tmp_path):
    got = _answer(_policy(tmp_path), CONSTANTS)
    assert got == {"caps": [120_000, 30, 900.0], "defer": 900.0, "wait": 300.0,
                   "patience": 3600.0, "catch_up": 25 * 3600 * 1000}
    assert [type(v) for v in (got["defer"], got["wait"], got["patience"])] == [float] * 3
    assert {k: SHIPPED["agent"][k] for k in KEYS} == {
        "max_report_defer_seconds": 900, "catch_up_window_ms": 90_000_000,
        "follower_patience_seconds": 3600, "max_task_tokens": 120_000,
        "max_task_tool_calls": 30, "max_task_wall_clock_seconds": 900,
        "max_task_wait_seconds": 300}


def test_request_for_under_the_shipped_policy_is_todays_request(tmp_path):
    got = _answer(_policy(tmp_path), REQUEST)
    assert got == {"caps": [120_000, 30, 900.0], "wait": 300.0}


def test_a_background_tasks_caps_follow_the_planted_policy(tmp_path):
    got = _answer(_policy(tmp_path, max_task_tokens=777, max_task_tool_calls=3,
                          max_task_wall_clock_seconds=45), REQUEST)
    assert got["caps"] == [777, 3, 45.0], "request_for's caps are not the policy's"


def test_a_background_tasks_wait_budget_follows_the_planted_policy(tmp_path):
    got = _answer(_policy(tmp_path, max_task_wait_seconds=41), REQUEST)
    assert got["wait"] == 41.0
    assert _answer(_policy(tmp_path, max_task_wait_seconds=41), CONSTANTS)["wait"] == 41.0


def test_the_deferral_cap_deliver_leg_waits_is_the_planted_one(tmp_path):
    got = _answer(_policy(tmp_path, max_report_defer_seconds=1), DEFER)
    assert 0.9 <= got["waited"] < 5, f"a busy foreground held the report {got['waited']} s"


def test_the_followers_patience_and_the_catch_up_window_follow_the_planted_policy(tmp_path):
    got = _answer(_policy(tmp_path, follower_patience_seconds=11, catch_up_window_ms=2222),
                  CONSTANTS)
    assert (got["patience"], got["catch_up"]) == (11.0, 2222)


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("bad", [..., 0, -1, 1.5, "2", True, None])
def test_a_missing_or_invalid_key_stops_the_process_naming_it(tmp_path, key, bad):
    got = _run(_policy(tmp_path, **{key: bad}), IMPORT)
    assert got.returncode != 0, f"agent.{key}={bad!r} was accepted"
    assert f"agent.{key}" in got.stderr, f"the refusal does not name it: {got.stderr[-400:]}"


def test_an_agent_block_with_no_such_keys_stops_the_process_too(tmp_path):
    body = {k: v for k, v in SHIPPED.items() if k != "agent"}
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    got = _run(path, IMPORT)
    assert got.returncode != 0 and "agent." in got.stderr
