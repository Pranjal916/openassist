"""A background chain the owner kept on this machine."""

from __future__ import annotations

import asyncio

import pytest

from core.config import routing as dial_mod
from core.db.events import SqliteEventSink
from core.inference import chosen as chosen_mod, modelcache, resolve as resolve_mod
from core.inference.model import ChatResult
from core.inference.router import Policy, route as route_of
from core.inference.routewords import route_words
from core.agent.loop import executors
from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from core.agent.subagents import route as subagentroute
from core.agent.subagents.escalate import should_escalate
from core.types import Caps, Context, Route, Task, TaskSpec, now_ms

PIN = {"models": {"chain": ["openai/gpt-4o"], "background": ["ollama-local/*"]}}


@pytest.fixture
def dial(monkeypatch):
    """The pinned dial, and a machine with (or without) a local model."""
    def use(models=PIN, local=("qwen2.5:14b",)):
        monkeypatch.setattr(dial_mod, "current", lambda: dial_mod.Dial(models))
        monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: tuple(local) if slug == "ollama-local" else ())
        monkeypatch.setattr(chosen_mod, "held", lambda: {("ollama-local", m) for m in local})        # the owner chose them
    use()
    return use


def _run(conn, trace: str, *, why: str | None = subagentroute.WHY_BACKGROUND, status: str = "error") -> None:
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "a task", "memory", "", "provider:ollama-local", Caps(), now_ms())
    conn.execute("UPDATE runs SET effort = 'light', began_ms = ?, route_why = ? WHERE trace_id = ?", (now_ms(), why, trace))
    sink.finish_run(trace, status, now_ms(), "an answer")


class _Answer:
    def chat(self, messages, *, model, **_):
        return ChatResult(text="done", model=model, provider="x", tokens_in=1, tokens_out=1)


def _built(db, monkeypatch, trace: str, *, chain: tuple[str, ...]) -> list[tuple[str, bool]]:
    """`[(provider, contained)]` for each member `execute_provider` builds for this run."""
    from core.inference import model as model_mod

    seen: list[tuple[str, bool]] = []

    def client_for(role="chat", *, provider=None, model="", contained=False, **_):
        seen.append((provider, contained))
        return _Answer()

    monkeypatch.setattr(model_mod, "client_for", client_for)
    monkeypatch.setattr(executors, "ingest_quietly", lambda *a, **k: None)
    route = Route(adapter="provider:ollama-local", ns="memory", caps=Caps(), model="qwen2.5:14b", chain=chain)
    asyncio.run(executors.execute_provider(Task(prompt="hi", ns="memory"), route, Context(trace_id=trace), SqliteEventSink(db), conn=db))
    return seen


def test_a_light_task_builds_a_member_on_this_machine_contained(db, monkeypatch):
    """So an `ollama-local` repointed off the box is refused at the gate, as it is for the jobs; a cloud member of the same chain is not contained."""
    _run(db, "t-bg")
    assert _built(db, monkeypatch, "t-bg", chain=("ollama-local/qwen2.5:14b", "openai/gpt-4o")) == [
        ("ollama-local", True), ("openai", False)]


def test_a_run_that_is_not_a_background_task_builds_as_it_always_did(db, monkeypatch):
    _run(db, "t-chat", why="effort=standard → chat chain")
    assert _built(db, monkeypatch, "t-chat", chain=("ollama-local/qwen2.5:14b",)) == [("ollama-local", False)]


def test_a_stuck_task_on_the_pin_is_not_retried_on_the_chat_chain(db, dial):
    _run(db, "t-stuck")
    assert should_escalate(db, "t-stuck") == (False, "the background models are set to stay on this machine")
    dial({"models": {"chain": ["openai/gpt-4o"], "background": ["ollama-local/small"]}})
    ok, _why = should_escalate(db, "t-stuck")
    assert ok, "a background chain the owner named model by model still earns its one retry"


def test_with_no_local_model_the_task_says_so_in_the_owners_words(dial):
    dial(PIN, local=())
    kept = run_mod._role_chain(dial_mod.current(), RunRequest(text="t", role="background"))
    assert kept.members == () and kept.pinned_here and kept.why == resolve_mod.NO_LOCAL_BACKGROUND
    refused = route_of(TaskSpec(goal="t", raw="t"), policy=Policy(chain=kept.members, refusal=kept.why))
    assert not refused.allowed and refused.reason == resolve_mod.NO_LOCAL_BACKGROUND
    assert "no chat model" not in refused.reason and "no chat model" not in route_words(refused.rules_fired)
    plain = route_of(TaskSpec(goal="t", raw="t"), policy=Policy())
    assert plain.reason == "no chat model is set — pick one in Settings → Models", "the ordinary refusal is unchanged"


def test_with_a_local_model_the_pin_is_the_model_the_machine_has(dial):
    got = run_mod._role_chain(dial_mod.current(), RunRequest(text="t", role="background"))
    assert got.members == (("ollama-local", "qwen2.5:14b"),) and got.pinned_here
