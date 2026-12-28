"""`tool_progress` on the run bus: live subscribers get every frame."""

from __future__ import annotations

import asyncio

from core.agent.loop import runbus
from core.security import metered as metered_mod


def _progress(trace: str, span: str, n: int) -> None:
    metered_mod.tool_progress(trace, span, [f"line {n}"], n, n * 7)


def _span(trace: str, span: str) -> None:
    runbus.publish(trace, "span", {"kind": "tool_call", "span_id": span, "trace_id": trace})


def test_ten_thousand_progress_frames_keep_one_per_call_and_evict_no_span():
    runbus._reset_for_tests()
    runbus.register("t")
    runbus.publish("t", "routed", {"model": "m"})
    for call in range(30):
        runbus.publish("t", "tool_started", runbus.tool_started_frame("t", f"c{call}", "bash"))
        _span("t", f"c{call}")
    runbus.publish("t", "tool_started", runbus.tool_started_frame("t", "long", "bash"))
    for n in range(10_000):
        _progress("t", "long", n)
    ring = runbus.backlog_of("t")
    assert [name for name, _ in ring].count("tool_progress") == 1
    assert sum(1 for name, frame in ring if name == "span") == 30 and runbus.backlog_of("t")[0][0] == "routed"
    assert ring[-1] == ("tool_progress", {**ring[-1][1], "tail": ["line 9999"], "lines": 9999})
    assert runbus.live_topics()[0]["last"] == "tool_started" and runbus.live_topics()[0]["tool_span"] == "long"
    _span("t", "long")
    assert "tool_progress" not in [name for name, _ in runbus.backlog_of("t")]


def test_two_calls_at_once_each_keep_their_own_newest():
    runbus._reset_for_tests()
    runbus.register("t")
    for n in range(5):
        _progress("t", "a", n)
        _progress("t", "b", n + 100)
    kept = {frame["span_id"]: frame["lines"] for name, frame in runbus.backlog_of("t") if name == "tool_progress"}
    assert kept == {"a": 4, "b": 104}


def test_a_live_subscriber_gets_every_progress_frame():
    runbus._reset_for_tests()
    runbus.register("t")

    async def watch() -> list:
        seen = []
        agen = runbus.follow("t")
        first = asyncio.ensure_future(agen.__anext__())
        await asyncio.sleep(0)
        for n in range(3):
            _progress("t", "a", n)
        runbus.publish("t", "done", {})
        seen.append(await first)
        async for frame in agen:
            seen.append(frame)
        return seen

    seen = asyncio.run(watch())
    assert [frame["lines"] for name, frame in seen if name == "tool_progress"] == [0, 1, 2]


def test_progress_for_a_run_this_process_never_heard_of_makes_no_topic():
    runbus._reset_for_tests()
    _progress("stranger", "a", 1)
    assert runbus.live_topics() == [] and runbus.backlog_of("stranger") == []
