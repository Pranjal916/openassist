"""The loop's `compacting` announcement reaches the run's own topic as a frame (`core.agent.loop.executors._announce` -> `runbus.publish_compacting`), once at the start and once at the end."""

from __future__ import annotations

from core.agent.loop import executors, frames, runbus
from core.types import new_id


def test_the_loops_announcement_is_a_compacting_frame_on_the_runs_topic():
    trace = new_id()
    runbus.register(trace)
    executors._announce("compacting", trace, {"done": False})
    executors._announce("compacting", trace, {"done": True})
    seen = [frame for frame in runbus._TOPICS[trace].frames if frame[0] == "compacting"]
    assert [f[1]["done"] for f in seen] == [False, True] and all(f[1]["trace_id"] == trace for f in seen)
    assert "compacting" in frames.TURN_FRAMES


def test_a_run_nobody_watches_in_this_process_publishes_nothing():
    trace = new_id()
    runbus.publish_compacting(trace, False)
    assert trace not in runbus._TOPICS
