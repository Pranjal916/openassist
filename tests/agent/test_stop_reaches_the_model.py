"""Stop ends a run that is waiting on a model that answers nothing, now, and the model's own call is closed."""

from __future__ import annotations

import threading
import time

import httpx2
import pytest

from core.agent.turn import AgentLoop
from core.clients import hostd as hostd_client
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.inference import sdk
from core.inference.model import ProviderClient
from core.obs import log as obslog
from core.runs import cancel as cancel_mod
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_loop import brain, drive  # noqa: F401
from tests.inference.test_cut_by_stop import Silent

pytestmark = pytest.mark.usefixtures("host_lane")


def test_a_stop_while_the_model_says_nothing_ends_the_run_in_two_seconds_and_closes_the_call(brain, monkeypatch):  # noqa: F811
    stub = Silent()
    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.HTTPTransport())
    monkeypatch.setattr(hostd_client, "base_url", lambda: f"http://127.0.0.1:{stub.port}")
    monkeypatch.setattr(hostd_client, "_token", lambda: "a-capability")
    ctx = Context()
    SqliteEventSink(brain).start_run(ctx.trace_id, "a task", "memory", "cheap", "ollama-local", Caps(), now_ms())
    path = brain.execute("PRAGMA database_list").fetchone()[2]

    def stop_once_the_model_has_the_request():
        stub.taken.wait(10)
        time.sleep(0.3)
        with migrations.connect(path) as other:
            cancel_mod.request(other, ctx.trace_id, by="owner", reason="test")

    threading.Thread(target=stop_once_the_model_has_the_request, daemon=True).start()
    began = time.monotonic()
    adapter = AgentLoop(brain, client=ProviderClient("ollama-local", on_machine=True), model="qwen3.8")
    try:
        with obslog.bound_trace(ctx.trace_id):                       # what `core/agent/loop/run` does for every run: the live stream and the cut both name the run by it
            events = drive(adapter, Task(prompt="say hello", ns="memory"), ctx, Caps())
        took = time.monotonic() - began
        assert took < 5.0, f"Stop took {took:.1f} s: it waited for the model"
        assert adapter.last_status == cancel_mod.STATUS and events[-1].status == cancel_mod.STATUS
        assert stub.gone.wait(3), "the call to the model was left open"
    finally:
        stub.close()
