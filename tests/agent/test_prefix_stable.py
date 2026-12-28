"""Every call of a run starts with the bytes of the call before it."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.agent import specs as toolspecs
from core.agent.turn import AgentLoop
from core.compaction.domain import clear
from core.agent.context import persona
from core.inference import model as model_mod
from core.inference.chain import ChainClient, Member
from core.db.events import SqliteEventSink
from core.types import Caps, Context, Task
from tests.doubles import asks_for_a_checkpoint, write_note
from tests.agent.test_loop import allow_all, brain, turn  # noqa: F401
from tests.provider_replies import openai_completion

SLUG, MODEL = "ollama-local", "qwen2.5:7b-instruct"

#: A window of 7,700 puts the inline cap above 4,000 characters (a read, cut by the read tool at 4,000, is shown whole) and the trigger at 60% of the room. The request is about
#: 1,900 tokens before the first read and each read adds about a thousand, so the second call is under the trigger and the third over it: a pass comes before the THIRD call
#: and clears the first read. A tool schema or a persona sentence added to every call moves the request, and this window with it: it clears once from 7,300 to 8,300.
WINDOW = 7700
TRIGGER_PERCENT = 60


def _trigger_at_sixty(monkeypatch) -> None:
    from core.compaction.adapters import loop as compaction_loop
    from core.compaction.domain import numbers

    monkeypatch.setattr(compaction_loop, "policy", lambda: compaction_loop.Policy(percent=TRIGGER_PERCENT, max_prompt=numbers.MAX_PROMPT, seconds=float(numbers.SUMMARY_SECONDS)))


_SIDE_CALLS = ("You compress text", "You check whether one action")


class Wire:
    """hostd's route to `ollama-local` behind `ProviderClient`: the script's answers, and the request body the SDK put on the road for each call of the run."""

    PATH = "/v1/openai/ollama-local/chat/completions"

    def __init__(self, *turns) -> None:
        self.turns = list(turns)
        self.bodies: list[dict] = []

    def __call__(self, request):
        body = json.loads(request.content)
        system = str((body["messages"][0] if body["messages"] else {}).get("content") or "")
        if asks_for_a_checkpoint(body["messages"]) or system.startswith(_SIDE_CALLS):
            # the summariser, the extractor and the critic speak to the same client but are not
            # calls OF the run, so they are neither scripted nor captured
            return openai_completion("Established: A, B and C. Still to do: D.", prompt=600, out=30,
                                     reservation=None)
        reply = self.turns.pop(0)
        self.bodies.append(body)
        return openai_completion(reply.text, calls=[(c.id, c.name, c.arguments) for c in reply.tool_calls],
                                 prompt=0, out=1, reservation=None)


def _system() -> str:
    return (f"{persona.identity()}\n{persona.this_turn_for(SLUG, MODEL)}\n"
            f"{persona.style_block(None)}")


def _run(conn, wire: Wire, fake_hostd, *, prior=(), messages=None, loop=None):
    """One leg through the real chain and `ProviderClient`; returns the loop."""
    fake_hostd.on(Wire.PATH, wire)
    chain = ChainClient([(Member(SLUG, MODEL), model_mod.ProviderClient(SLUG), None)],
                        conn=conn, fallback=False)
    loop = loop or AgentLoop(conn, client=chain)
    loop.client = chain
    ctx = Context(system_prompt=_system())

    sink = SqliteEventSink(conn)

    async def go():
        async for event in loop.run_task(Task(prompt="read them", ns="memory"), ctx, Caps()):
            sink.emit(event)      # the event sink: a tool's whole output is on record by the next call

    asyncio.run(go())
    return loop


def _reads(conn_note_prefix: str, n: int) -> None:
    for i in range(n):
        write_note(f"memory/{conn_note_prefix}{i}.md", f"note {i} " + chr(65 + i) * 9000)


def _three_calls(brain, monkeypatch, fake_hostd, tag):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: WINDOW)
    _trigger_at_sixty(monkeypatch)
    _reads(tag, 2)
    wire = Wire(turn("", ("a", "memory_read", {"path": f"memory/{tag}0.md"}), tokens_in=0),
                turn("", ("b", "memory_read", {"path": f"memory/{tag}1.md"}), tokens_in=0),
                turn("done", tokens_in=0))
    loop = _run(brain, wire, fake_hostd)
    return wire, loop


def _tools(body) -> str:
    return json.dumps(body.get("tools"))


def _prefix_wall(bodies: list[dict], rewritten: frozenset[int] = frozenset()) -> None:
    for at, (before, after) in enumerate(zip(bodies, bodies[1:], strict=False), start=1):
        assert _tools(after) == _tools(before), (
            "the tool list sent on a later call differs from the call before it: "
            f"{[t['function']['name'] for t in before.get('tools') or []]} then "
            f"{[t['function']['name'] for t in after.get('tools') or []]}")
        assert after["messages"][0] == before["messages"][0], "the system message of a later call differs from the call before it"
        if at in rewritten:
            continue
        was = json.dumps(before["messages"])[:-1]
        now = json.dumps(after["messages"])
        assert now.startswith(was), (
            "the serialized messages of a later call do not begin with the call before it")


def _stubbed(body: dict) -> list[int]:
    """Where in a request's messages a cleared output sits."""
    return [i for i, m in enumerate(body["messages"]) if clear.is_stub(m.get("content"))]


def test_a_run_never_rewrites_its_own_prefix(brain, monkeypatch, fake_hostd):  # noqa: F811
    wire, loop = _three_calls(brain, monkeypatch, fake_hostd, "wall")

    assert len(wire.bodies) == 3 and [r.rung for r in loop.compactions] == ["clear"], (
        f"the run did not clear exactly once; the wall tests nothing: {[r.line() for r in loop.compactions]}")
    assert not _stubbed(wire.bodies[1]) and len(_stubbed(wire.bodies[2])) == 1, "the pass did not come before call three and clear the one read"
    _prefix_wall(wire.bodies, rewritten=frozenset({2}))
    before, after = wire.bodies[1]["messages"], wire.bodies[2]["messages"]
    assert [i for i, (was, now) in enumerate(zip(before, after, strict=False)) if was != now] == _stubbed(wire.bodies[2]), (
        "the pass changed a message other than the output it cleared")


def test_the_wall_fails_when_a_tool_joins_mid_run(brain, monkeypatch, fake_hostd):  # noqa: F811
    monkeypatch.setattr(AgentLoop, "_offered", lambda self, tools: (
        [*tools, toolspecs.RECALL_SPEC] if any(clear.is_stub(m.get("content")) for m in self.messages) else tools))
    wire, _ = _three_calls(brain, monkeypatch, fake_hostd, "neg")

    with pytest.raises(AssertionError, match="tool list"):
        _prefix_wall(wire.bodies, rewritten=frozenset({2}))


def test_turn_two_reuses_turn_ones_system_message_built_by_the_context_stage(  # noqa: F811
        brain, monkeypatch, fake_hostd):
    """The local lane end to end: the system prompt is NOT held constant here."""
    from core.agent.loop import run as run_mod
    from core.agent.loop.run import RunRequest
    from core.memory.adapters import index as index_mod
    from core.sessions import store as sessions_mod

    write_note("memory/tent.md", "- The camping tent lives in the garage rafters — you, chat, 2000-01-01")
    index_mod.reindex(brain)
    built: list[str] = []
    asked: list[str] = []

    async def capture(task, route, ctx, sink, **_):
        built.append(ctx.system_prompt or "")
        asked.append(task.context)
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", capture)
    session = sessions_mod.create(brain, ns="work").id
    for i, question in enumerate(["what was my tyre pressure at the March tune-up?",
                                  "where is the camping tent kept?"]):
        asyncio.run(run_mod.execute_task(brain, RunRequest(
            text=question, ns="work", interactive=True, source="chat", provider=(SLUG, MODEL),
            workdir_key=session)))
    assert "62 psi" in asked[0], "turn one retrieved nothing; the wall would prove nothing"
    assert "62 psi" not in built[0], "a hit went into the system block, which is the same in every chat"

    bodies = []
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    for system in built:
        wire = Wire(turn("ok", tokens_in=0))
        fake_hostd.on(Wire.PATH, wire)
        chain = ChainClient([(Member(SLUG, MODEL), model_mod.ProviderClient(SLUG), None)],
                            conn=brain, fallback=False)

        async def go(chain=chain, system=system):
            async for _ in AgentLoop(brain, client=chain).run_task(
                    Task(prompt="read them", ns="memory"), Context(system_prompt=system), Caps()):
                pass

        asyncio.run(go())
        bodies.append(wire.bodies[0])

    assert bodies[1]["messages"][0] == bodies[0]["messages"][0], (
        "turn two's system message on the local lane is not turn one's")
