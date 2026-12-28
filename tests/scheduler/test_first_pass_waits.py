"""The clock's first pass waits for what a run reaches (`core.jobs.scheduler.ready`)."""

from __future__ import annotations

import asyncio

from core.jobs.scheduler import daemon as daemon_mod
from core.jobs.scheduler import liveness
from core.jobs.scheduler import ready as ready_mod
from core.agent.loop.bootstrap import SCHEDULER_LOOP


def serve(db, monkeypatch, answers, *, patience=None):
    """A daemon whose probe answers `answers` in turn (the last one for ever), serving one pass; the passes it ran and what it said come back."""
    ran, said = [], []

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        ran.append(last_beat_ms)
        return []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    asked = iter(answers)
    last = [answers[-1]]
    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    monkeypatch.setattr(daemon_mod, "READY_POLL_S", 0.01)
    if patience is not None:
        monkeypatch.setattr(daemon_mod, "READY_PATIENCE_S", patience)
    probe = lambda: next(asked, last[0])                                                     # noqa: E731
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=said.append, ready=probe, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    return ran, said


def test_no_job_fires_until_the_sentinel_hostd_and_agent_answer_and_the_pass_keeps_the_pulse_the_last_process_left(db, monkeypatch):
    liveness.beat(db, jobs=1, tick_s=0.01, started_ms=1)                                     # the last process's pulse
    left = liveness.last_beat(db)
    ran, said = serve(db, monkeypatch, ["the agent", "the agent", None])
    assert ran == [left], "one pass, after the answers, anchored on the pulse from before this process (the wake anchor), not on the beats it wrote while it waited"
    assert [line for line in said if "waiting for" in line] == ["  waiting for the agent before the first run"], "said once, not per poll"


def test_a_stack_that_never_answers_runs_the_pass_anyway_and_says_so(db, monkeypatch):
    ran, said = serve(db, monkeypatch, ["the agent"], patience=0.0)
    assert len(ran) == 1 and any("the agent still does not answer" in line and "running anyway" in line for line in said)


def test_a_clock_with_no_probe_waits_for_nothing(db, monkeypatch):
    ran, said = [], []

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        ran.append(1)
        return []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=said.append, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    assert ran == [1] and not any("waiting for" in line for line in said)


def test_the_probe_names_the_first_service_that_does_not_answer(monkeypatch):
    sentinel = {"status": "ok", "policy_sha256": "abc"}
    seen: dict[str, dict | None] = {"sentinel": sentinel, "hostd": {"status": "ok"}, "agent": {"status": "ok"}}
    monkeypatch.setattr(ready_mod.gateway_client, "gateway_url", lambda: "http://sentinel")
    monkeypatch.setattr(ready_mod.hostd_client, "base_url", lambda: "http://hostd")
    monkeypatch.setattr(ready_mod.cell_client, "base_url", lambda: "http://agent")
    monkeypatch.setattr(ready_mod.cell_client, "configured", lambda: True)
    monkeypatch.setattr(ready_mod, "_answer", lambda url, headers=None, timeout=None: seen[url.split("//")[1].split("/")[0]])
    assert ready_mod.waiting_on() is None
    seen["sentinel"] = {"status": "ok"}                                                      # liveness only: the bearer was not taken
    assert ready_mod.waiting_on() == "the sentinel"
    seen["sentinel"], seen["hostd"] = sentinel, None
    assert ready_mod.waiting_on() == "the key holder"
    seen["hostd"], seen["agent"] = {"status": "ok"}, None
    assert ready_mod.waiting_on() == "the agent"
    monkeypatch.setattr(ready_mod.cell_client, "configured", lambda: False)                  # a host with no room asks nothing of one
    assert ready_mod.waiting_on() is None


def test_a_job_the_sentinel_would_not_mint_for_says_that_nothing_ran_without_a_class_name_or_a_trace_id(db, monkeypatch):
    from core.jobs import builtin as builtin_mod
    from core.jobs.scheduler import queue as queue_mod
    from core.jobs.scheduler.schedule import Job
    from core.security import turn as turn_mod

    def refused(conn, job, **_kw):
        raise turn_mod.MintRefused("0f3c9a7d1e2b4c5d was not minted a capability (the gateway could not be asked)")

    monkeypatch.setattr(builtin_mod, "handler_for", lambda name: refused)
    job = Job(box="console", name="verify-chain", task="x", every="day", at="05:30", tz="America/Los_Angeles", handler="verify-chain")
    done = asyncio.run(daemon_mod.run_job(db, job, 1, job_run_id=queue_mod.claim(db, "verify-chain", 1), loop=SCHEDULER_LOOP))
    assert done.status == "failed" and done.reason == daemon_mod.NOT_STARTED
    assert "MintRefused" not in done.reason and "0f3c" not in done.reason


def _left_anchor(db, anchor_ms):
    """The pulse the last process left: a beat at the top of its loop, then moved back to `anchor_ms` so a later write shows."""
    liveness.beat(db, jobs=1, tick_s=0.01, started_ms=1)
    db.execute("UPDATE scheduler_pulse SET anchor_ms = ?", (anchor_ms,))
    db.commit()


def test_the_pass_that_goes_on_to_run_a_tick_moves_the_anchor(db, monkeypatch):
    _left_anchor(db, 5_000)
    ran, _said = serve(db, monkeypatch, ["the agent", None])
    assert liveness.last_anchor(db) > 5_000 and ran == [5_000]


def test_the_gap_pulse_is_not_the_loop_coming_round(db, monkeypatch):
    """The watch read in the gap beats for the self-watch, and a crash in the middle of a long read must restart from where the loop last came round."""
    beats = []
    real = liveness.beat
    monkeypatch.setattr(liveness, "beat", lambda conn, **kw: (beats.append(kw.get("anchor", True)), real(conn, **kw))[1])

    async def fake_tick(conn, jobs=None, *, now=None, log=None, last_beat_ms=None, pulse=None, loop=None):
        return []

    async def fake_recover(conn, *, log=None, pulse=None, loop=None):
        return []

    async def fake_watch(conn, *, log=None, pulse=None, every_s=None):
        del beats[:]
        pulse()
        return []

    monkeypatch.setattr(daemon_mod, "tick", fake_tick)
    monkeypatch.setattr(daemon_mod, "recover", fake_recover)
    monkeypatch.setattr(daemon_mod, "run_watch_step", fake_watch)
    monkeypatch.setattr(daemon_mod, "load_jobs", lambda: [])
    asyncio.run(daemon_mod.Daemon(db, tick_s=0.01, log=lambda _line: None, loop=SCHEDULER_LOOP).serve(max_ticks=1))
    assert beats == [False]
