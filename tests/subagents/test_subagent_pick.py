"""A background task answers on the model the owner picked for the chat."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.config import routing as dial_mod
from core.inference import chain as chain_mod
from core.inference import model as model_mod
from core.inference import router as router_mod
from core.inference.model import ChatResult, ModelUnavailable
from core.agent.loop import replay as replay_mod
from core.agent.loop import resume as resume_mod
from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from core.agent.subagents import route as subagentroute
from core.agent.subagents import tasks as subagents
from tests.doubles import parent_run

pytestmark = pytest.mark.usefixtures("host_lane")

LOCAL = ("ollama-local", "qwen2.5:7b-instruct")
CLOUD = ("openai", "gpt-5")
CLOUD_TOO = ("anthropic", "claude-sonnet-5-5")
#: The cloud member FIRST, so a child that rides the chain asks the cloud before it asks anything on this machine.
CHAIN = (CLOUD, LOCAL)


class Wire:
    """`model.client_for`, recorded: which endpoints were built for a run and which were asked."""

    def __init__(self, *, fails: set[str] = frozenset()):
        self.built: list[tuple[str, str]] = []
        self.asked: list[tuple[str, str]] = []
        self.fails = set(fails)

    def client_for(self, role="chat", *, provider=None, model="", **_kw):
        # The machine's own utility model (memory's query rewrite, the summariser) is asked by role and names no provider: it is
        # never the chain's, so it is not an endpoint the task's answer could have gone to.
        if provider:
            self.built.append((provider, model))
        return _Client(self, provider)

    @property
    def endpoints(self) -> set[str]:
        return {slug for slug, _ in self.asked}


class _Client:
    on_machine = False

    def __init__(self, wire: Wire, provider: str):
        self.wire, self.provider = wire, provider

    def chat(self, messages, *, model, **_kw):
        if self.provider:
            self.wire.asked.append((self.provider, model))
        if self.provider in self.wire.fails:
            raise ModelUnavailable("503 from the router", status=503)
        return ChatResult(text="done", model=model, provider=self.provider, tokens_in=5, tokens_out=2)


@pytest.fixture
def wire(monkeypatch):
    seen = Wire()
    monkeypatch.setattr(model_mod, "client_for", seen.client_for)
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: CHAIN)
    return seen


def _parent(**kw) -> RunRequest:
    return RunRequest(text="the question", trace_id="parent", interactive=True, source="chat", **kw)


def _spec(**kw) -> subagents.SubagentSpec:
    return subagents.SubagentSpec(task="read the two files", title="read", **kw)


def _child(parent: RunRequest, *, trace_id: str = "child", **spec_kw) -> RunRequest:
    spec = _spec(**spec_kw)
    route = subagentroute.resolve(spec, parent, dial=dial_mod.current())
    return subagents.request_for(spec, parent, route, trace_id=trace_id)


def _run(db, request: RunRequest):
    return asyncio.run(run_mod.execute_task(db, request))


def _route_of(db, trace_id: str) -> dict:
    return json.loads(db.execute("SELECT route FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()["route"])


def test_a_local_pick_with_a_cloud_chain_never_reaches_the_cloud(db, wire):
    """THE LEAK. The chain is [cloud, local]; the owner picked the local model for privacy. The child asks only the local one."""
    request = _child(_parent(provider=LOCAL))

    outcome = _run(db, request)

    assert outcome.status == "ok"
    assert wire.built == [LOCAL] and wire.asked == [LOCAL], "the child was built or asked on an endpoint the owner did not pick"
    assert CLOUD[0] not in wire.endpoints


def test_with_no_pick_the_child_rides_the_chain_as_before(db, wire):
    """Auto stays Auto: the chain answers, cloud member first, exactly as a chat turn does."""
    request = _child(_parent())

    _run(db, request)

    assert request.provider is None and wire.asked[0] == CLOUD


def test_a_child_carries_the_pick_whatever_the_effort(db, wire, monkeypatch):
    """`effort=light` rides `models.background` for a chat on Auto; a pick beats it."""
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (CLOUD_TOO,) if role == "background" else CHAIN)
    light = _child(_parent(provider=LOCAL), effort="light")

    _run(db, light)

    assert wire.asked == [LOCAL], "the light model answered a chat the owner pinned to another"
    assert subagentroute.resolve(_spec(effort="light"), _parent(provider=LOCAL), dial=dial_mod.current()).why != subagentroute.WHY_BACKGROUND


def test_a_retry_keeps_the_pick(db, wire):
    """`retry_route` is the chat chain with no light model; given a parent that picked, it is the pick."""
    parent = _parent(provider=LOCAL)
    route = subagentroute.retry_route(parent)
    request = subagents.request_for(_spec(), parent, route, trace_id="retry")

    _run(db, request)

    assert request.provider == LOCAL and wire.asked == [LOCAL]


def test_a_pick_has_no_fallback_and_a_failing_child_says_so(db, wire):
    """Invariant 6: the picked model's failure is the child's. The chain's other members are not asked in its place."""
    wire.fails = {LOCAL[0]}
    request = _child(_parent(provider=LOCAL))

    outcome = _run(db, request)

    assert outcome.status == "error"
    assert wire.asked == [LOCAL], "a failing pick fell through to the chain"
    row = db.execute("SELECT status, output FROM runs WHERE trace_id = 'child'").fetchone()
    assert row["status"] == "error" and row["output"], "the failure left the child with nothing to report"


def test_a_cloud_pick_is_the_childs_too_and_the_chains_local_member_is_not_asked(db, wire, monkeypatch):
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (LOCAL,))
    request = _child(_parent(provider=CLOUD))

    _run(db, request)

    assert wire.asked == [CLOUD] and request.provider == CLOUD


def test_allow_cloud_is_never_widened_a_cloud_pick_under_a_pinned_parent_is_refused_not_moved(db, monkeypatch):
    """The parent is pinned to this machine (`allow_cloud=False`)."""
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (LOCAL,))
    request = _child(_parent(provider=CLOUD, allow_cloud=False))
    assert request.allow_cloud is False and request.provider == CLOUD

    outcome = _run(db, request)

    assert outcome.status == "refused", outcome.output
    route = _route_of(db, "child")
    assert route["local_only"] is True and route["chain"] == [], "the refusal came with a chain to fall back to"
    assert "provider-explicit(openai/gpt-5)" in route["rules_fired"]


def test_a_refused_pick_reaches_the_parent_through_join_in_the_refusals_own_words(db, monkeypatch):
    """A pick has no fallback, so a child that cannot get its model has nothing to report but that."""
    from core.sessions import store as sessions_mod

    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: (LOCAL,))
    parent = parent_run(db, sessions_mod.create(db, title="c").id)
    child = subagents.create_row(db, parent, "span-1", title="read", task="read the two files")

    outcome = _run(db, _child(_parent(provider=CLOUD, allow_cloud=False), trace_id=child))
    told, reason = subagents.join_answer(db, parent, {}, seconds_left=None, stopped=lambda: False)

    assert outcome.status == "refused" and reason is None
    assert "Background · read · refused" in told and outcome.output[:60] in told


def test_a_child_is_never_wider_than_its_parent_whatever_the_pick(db, wire):
    for allow in (True, False):
        for pick in (None, LOCAL, CLOUD):
            assert _child(_parent(provider=pick, allow_cloud=allow)).allow_cloud is allow


def test_a_reader_takes_a_local_pick(db, wire, plugin_that_reads):
    request = _child(_parent(provider=LOCAL), kind="reader", plugin=plugin_that_reads)

    _run(db, request)

    assert request.provider == LOCAL and wire.asked == [LOCAL]


def test_a_reader_with_a_cloud_pick_stays_on_its_chain(db, wire, plugin_that_reads):
    """A reader holds a plugin's raw output."""
    request = _child(_parent(provider=CLOUD_TOO), kind="reader", plugin=plugin_that_reads)

    _run(db, request)

    assert request.provider is None, "a reader was moved onto the cloud model the chat was picked on"
    assert wire.asked[0] == CLOUD and CLOUD_TOO not in wire.asked


@pytest.fixture
def plugin_that_reads(monkeypatch):
    from core.agent.subagents import reader as reader_mod

    monkeypatch.setattr(reader_mod.mcp_tools, "reads_by_plugin", lambda: {"files": ["read_file"]})
    return "files"


def test_a_parent_resumed_after_a_card_still_hands_its_pick_to_the_children_it_spawns(db, wire):
    """A resumed leg has no request: `parent_request` rebuilds one from the parent's row, and the pick is on the row."""
    _run(db, RunRequest(text="the question", trace_id="parent", interactive=True, source="chat", provider=LOCAL))

    rebuilt = subagents.parent_request(db, "parent")

    assert rebuilt.provider == LOCAL
    assert _child(rebuilt).provider == LOCAL


def test_a_parent_started_on_the_chain_hands_no_pick_on(db, wire):
    _run(db, RunRequest(text="the question", trace_id="parent", interactive=True, source="chat"))

    assert subagents.parent_request(db, "parent").provider is None


def test_a_child_that_parked_on_a_card_resumes_on_the_pick_and_not_on_the_chain(db, wire):
    """The child's own row keeps its route; the resumed leg is rebuilt from that row."""
    _run(db, _child(_parent(provider=LOCAL)))
    with db:
        db.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = 'child'")
    replay_mod.checkpoint(db, "child", "messages", [{"role": "user", "content": "read the two files"}])
    plan = replay_mod.plan_resume(db, "child")
    assert plan.resumable and plan.was_chain is False

    route = resume_mod._route_for_resume(plan, router_mod, conn=db)
    members, fallback = chain_mod.members_of(route)

    assert [m.name for m in members] == ["ollama-local/qwen2.5:7b-instruct"] and fallback is False


def test_a_child_that_rode_the_chain_resumes_on_the_chain(db, wire):
    """Unchanged for Auto: the resumed leg is rebuilt from Settings as it stands now."""
    _run(db, _child(_parent()))
    with db:
        db.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = 'child'")
    replay_mod.checkpoint(db, "child", "messages", [{"role": "user", "content": "read the two files"}])
    plan = replay_mod.plan_resume(db, "child")

    members, fallback = chain_mod.members_of(resume_mod._route_for_resume(plan, router_mod, conn=db))

    assert fallback is True and [m.name for m in members][0] == "openai/gpt-5"


def test_spawn_answers_with_the_model_the_task_will_run_on(db_conn, wire, monkeypatch):
    """The `spawn` tool names the model it started the task on, so the parent can say what it asked."""
    started = []
    monkeypatch.setattr("core.agent.subagents.spawn._start_on_this_process",
                        lambda path, request, label, conversation_id: started.append(request))
    from core.sessions import store as sessions_mod

    conversation = sessions_mod.create(db_conn, title="c").id
    parent = parent_run(db_conn, conversation)
    live = RunRequest(text="q", trace_id=parent, interactive=True, source="chat", provider=LOCAL)

    with subagents.as_parent(live):
        said = json.loads(subagents.spawn(db_conn, {"task": "read the files", "title": "read"}, trace_id=parent, span_id="s1"))

    assert said["model"] == "ollama-local/qwen2.5:7b-instruct" and said["status"] == "queued"
    assert started[0].provider == LOCAL
    why = db_conn.execute("SELECT route_why FROM runs WHERE trace_id = ?", (said["subagent"],)).fetchone()["route_why"]
    assert "qwen2.5:7b-instruct" in why and why != subagentroute.WHY_BACKGROUND
