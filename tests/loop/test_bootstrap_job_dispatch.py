"""`core.agent.loop.bootstrap.SCHEDULER_LOOP.execute_task`."""

from __future__ import annotations


from core.agent.loop import bootstrap


def test_a_job_with_no_room_configured_runs_in_process(monkeypatch):
    """Host lane: nothing names a room, so the adapter falls through to the ordinary in-process call."""
    from core.clients import cell as cell_client
    from core.agent.loop import run as run_mod

    monkeypatch.setattr(cell_client, "configured", lambda: False)

    calls = []

    async def _fake_execute(conn, request, *, on_event=None):
        calls.append(request)
        return object()

    monkeypatch.setattr(run_mod, "execute_task", _fake_execute)

    import asyncio
    asyncio.run(bootstrap.SCHEDULER_LOOP.execute_task(
        object(), text="do a thing", ns="work", tier="cheap", job="curate",
        trace_id="t-host-lane", unattended=True))

    assert len(calls) == 1, "the host-lane branch did not call core.agent.loop.run.execute_task"
    assert calls[0].job == "curate"
    assert calls[0].trace_id == "t-host-lane"


def test_a_job_with_a_room_configured_is_pushed_to_it(monkeypatch):
    """Container lane: the adapter never touches `core.agent.loop.run.execute_task` at all."""
    from core.clients import cell as cell_client
    from core.agent.loop import relay as relay_mod
    from core.agent.loop import run as run_mod

    monkeypatch.setattr(cell_client, "configured", lambda: True)

    pushed = []

    async def _fake_run_job_in_the_room(job, trace_id, *, caps=None):
        pushed.append((job, trace_id, caps))
        return object()

    monkeypatch.setattr(relay_mod, "run_job_in_the_room", _fake_run_job_in_the_room)

    local_calls = []

    async def _fake_execute(conn, request, *, on_event=None):
        local_calls.append(request)
        return object()

    monkeypatch.setattr(run_mod, "execute_task", _fake_execute)

    import asyncio
    asyncio.run(bootstrap.SCHEDULER_LOOP.execute_task(
        object(), text="do a thing", ns="work", tier="cheap", job="curate",
        trace_id="t-cell-lane", unattended=True))

    assert pushed == [("curate", "t-cell-lane", None)]
    assert local_calls == [], 'a room is configured and the job was still run in this process rather than pushed to it'


def test_the_jobs_own_caps_travel_with_the_push(monkeypatch):
    """The capability's TTL (`core.agent.loop.relay.launch_job_in_the_room`) comes from the job's own wall-clock cap."""
    from core.clients import cell as cell_client
    from core.agent.loop import relay as relay_mod
    from core.types import Caps

    monkeypatch.setattr(cell_client, "configured", lambda: True)

    pushed = []

    async def _fake_run_job_in_the_room(job, trace_id, *, caps=None):
        pushed.append(caps)
        return object()

    monkeypatch.setattr(relay_mod, "run_job_in_the_room", _fake_run_job_in_the_room)

    caps = Caps(max_wall_clock_s=1234.0)
    import asyncio
    asyncio.run(bootstrap.SCHEDULER_LOOP.execute_task(
        object(), text="do a thing", ns="work", tier="cheap", job="curate",
        trace_id="t-caps", unattended=True, caps=caps))

    assert pushed == [caps]


def test_a_call_with_no_job_name_never_reaches_the_room_branch(monkeypatch):
    """`core.cli.runs._run` (`openassist run`) and every turn call `core.agent.loop.run.execute_task` directly and
    never reach this adapter at all — this pins the one guard that would matter if that ever changed: a call
    with no job name runs in-process whatever `cell_client.configured()` says, because nothing named which
    shipped job to look up on the far side of `/job`."""
    from core.clients import cell as cell_client
    from core.agent.loop import relay as relay_mod
    from core.agent.loop import run as run_mod

    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(relay_mod, "run_job_in_the_room",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError(
                            "pushed to the agent with no job name")))

    calls = []

    async def _fake_execute(conn, request, *, on_event=None):
        calls.append(request)
        return object()

    monkeypatch.setattr(run_mod, "execute_task", _fake_execute)

    import asyncio
    asyncio.run(bootstrap.SCHEDULER_LOOP.execute_task(
        object(), text="an interactive-shaped call", ns="work", tier="cheap"))

    assert len(calls) == 1


def _host_lane_job_publishing_a_metered_frame(monkeypatch):
    """A host-lane run whose parented model call put a frame on the bus, as `metered` does."""
    from core.clients import cell as cell_client
    from core.agent.loop import run as run_mod
    from core.agent.loop import runbus

    monkeypatch.setattr(cell_client, "configured", lambda: False)

    async def _fake_execute(conn, request, *, on_event=None):
        runbus.publish(request.trace_id, "span", {"kind": "model_call"})
        return object()

    monkeypatch.setattr(run_mod, "execute_task", _fake_execute)

    import asyncio

    def run(trace_id):
        asyncio.run(bootstrap.SCHEDULER_LOOP.execute_task(
            object(), text="do a thing", ns="work", tier="cheap", job="curate",
            trace_id=trace_id, unattended=True))
    return run


def test_a_host_lane_job_leaves_its_runbus_topic_finished(monkeypatch):
    from core.agent.loop import runbus

    runbus._reset_for_tests()
    _host_lane_job_publishing_a_metered_frame(monkeypatch)("t-host-1")

    assert not runbus.is_live("t-host-1")
    assert runbus.terminal_frame("t-host-1") is not None


def test_runbus_topics_stay_bounded_across_host_lane_job_runs(monkeypatch):
    from core.agent.loop import runbus

    runbus._reset_for_tests()
    run = _host_lane_job_publishing_a_metered_frame(monkeypatch)
    for n in range(runbus._MAX_FINISHED + 20):
        run(f"t-host-{n}")

    assert len(runbus._TOPICS) <= runbus._MAX_FINISHED
