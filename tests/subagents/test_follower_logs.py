"""A background task's follower that fails says so in the log, with the traceback."""

from __future__ import annotations

import logging
import time

from core.agent.loop import relay as relay_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.subagents import follower


def test_a_follower_that_fails_is_logged_with_its_traceback(monkeypatch, caplog, tmp_path):
    async def relay_breaks(*_a, **_k):
        raise RuntimeError("the relay broke")

    def reconcile_breaks(*_a, **_k):
        raise RuntimeError("the reconcile broke too")

    monkeypatch.setattr(runbus_mod, "register", lambda _trace: None)
    monkeypatch.setattr(relay_mod, "_relay", relay_breaks)
    monkeypatch.setattr(relay_mod, "_reconcile", reconcile_breaks)
    monkeypatch.setattr(follower.turn_mod, "end_turn", lambda _trace: None)
    caplog.set_level(logging.WARNING)

    assert follower.follow_in_the_room(tmp_path / "x.db", "trace-follow-1") is True
    deadline = time.monotonic() + 10
    while "trace-follow-1" in follower._FOLLOWING and time.monotonic() < deadline:
        time.sleep(0.02)

    logged = [r for r in caplog.records if "trace-follow-1" in r.getMessage()]
    assert logged and logged[0].exc_info and "reconcile broke too" in str(logged[0].exc_info[1])
