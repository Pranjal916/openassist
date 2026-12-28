"""A read a turn's group already ran is a call that was performed."""

from __future__ import annotations

import pytest

from core.agent.loop import replay
from core.runs import cancel as cancel_mod
from core.security import critic as critic_mod, gateway_client, metered as metered_mod
from core.security.gateway_client import Decision, Run
from core.sessions import store as sessions_mod
from core.types import new_id
from tests.agent.test_loop import brain, turn  # noqa: F401
from tests.agent.test_steering import Steered, _send
from tests.agent.test_transcript import _answer_turn, _ask

pytestmark = pytest.mark.usefixtures("host_lane")

FOUND = "Search result: the library opens at nine."


def _gateway(monkeypatch, *, ask=()):
    def execute(**kwargs):
        if kwargs["tool_input"]["query"] in ask:
            return Run(decision=Decision("need_approval", "outbound-string-asks", "a card"), ran=False)
        return Run(decision=Decision("allow", "allowed", "no policy rule blocked this call"), ran=True, status=200,
                   content_type="text/plain", body=FOUND)

    monkeypatch.setattr(gateway_client, "execute", execute)


def _searches(*queries):
    return turn("", *((f"s{i}", "web_search", {"query": q}) for i, q in enumerate(queries)))


def _results(messages) -> dict[str, str]:
    return {m["tool_call_id"]: m["content"] for m in messages if m.get("role") == "tool"}


@pytest.fixture
def settled(brain, monkeypatch):
    from core.db import migrate

    path, real = brain.execute("PRAGMA database_list").fetchone()["file"], migrate.connect
    monkeypatch.setattr(migrate, "connect", lambda p=None, **k: real(p or path, **k))
    got: list[str] = []
    monkeypatch.setattr(metered_mod, "_LIVE_SETTLE", lambda trace, span: got.append(span))
    monkeypatch.setattr(critic_mod, "review", lambda *a, **k: critic_mod.Verdict("unavailable", ""))
    return got


def _begin(brain):
    session = sessions_mod.create(brain, title="t")
    return session, _ask(brain, session, "compare the library pages"), new_id()


def test_a_message_sent_while_the_group_read_does_not_unsay_the_reads(brain, monkeypatch, settled):
    session, asked, trace = _begin(brain)
    _gateway(monkeypatch)
    client = Steered(_searches("a", "b", "c"), turn("Done."), after={1: lambda: _send(brain, session, trace, "also check pricing")})

    _answer_turn(brain, session, asked, client, trace=trace)

    results = _results(client.seen[1])
    assert set(results) == {"s0", "s1", "s2"}
    assert all(FOUND in said for said in results.values()), results


def test_a_pause_in_the_group_keeps_the_reads_after_it_that_came_back(brain, monkeypatch, settled):
    session, asked, trace = _begin(brain)
    _gateway(monkeypatch, ask=("b",))
    client = Steered(_searches("a", "b", "c"))

    _, status = _answer_turn(brain, session, asked, client, trace=trace)

    assert status == "needs_approval"
    results = _results(replay.last_checkpoint(brain, trace, "messages"))
    assert FOUND in results["s0"] and FOUND in results["s2"], results
    assert "s1" not in results, "the call waiting on the card is answered by its own resume"
    rows = {r["span_id"]: r["status"] for r in brain.execute(
        "SELECT span_id, status FROM events WHERE trace_id = ? AND span_id LIKE 's%'", (trace,))}
    assert rows.get("s2") == "ok", f"the read that ran after the pause has no tool_call row: {rows}"


def test_a_stop_pressed_while_the_group_read_keeps_the_reads_that_came_back(brain, monkeypatch, settled):
    session, asked, trace = _begin(brain)
    _gateway(monkeypatch, ask=("a",))
    client = Steered(_searches("a", "b", "c"), after={1: lambda: cancel_mod.request(brain, trace)})

    _, status = _answer_turn(brain, session, asked, client, trace=trace)

    results = _results(replay.last_checkpoint(brain, trace, "messages"))
    assert FOUND in results["s1"] and FOUND in results["s2"], results
    assert "s0" in settled, "the call that did not run keeps its tool_started frame open"


# ----------------------------------------------------------------------------------- the step cap and the wall


def _group_past(monkeypatch, *, exit_: str):
    import asyncio
    from types import SimpleNamespace

    from core.agent import dispatch as dispatch_mod
    from core.runs.record import ToolResult
    from core.types import Caps
    from tests.agent.test_dispatch_mcp import _Attached, _Loop

    monkeypatch.setattr(dispatch_mod.loopgate, "decide", lambda *a, **kw: SimpleNamespace(
        allowed=True, needs_approval=False, rule="ok", reason="", exec_ticket=""))
    loop = _Loop()
    loop.transcript = object() if exit_ == "capped" else None
    loop._shown_as_ran = lambda call, *a: loop.events.append(("ran", call.id)) or loop.events[-1]
    loop._close_open_calls = lambda status: loop.events.append(("closed", status))
    loop._checkpoint = lambda *a: None
    attached = _Attached("ok")
    attached.handles = lambda name: name.startswith("mcp__")
    calls = [SimpleNamespace(id="c0", name="mcp__echo__shout", arguments={}),
             SimpleNamespace(id="s1", name="web_search", arguments={"query": "a"}),
             SimpleNamespace(id="s2", name="web_search", arguments={"query": "b"})]
    done = {"s1": ToolResult(FOUND), "s2": ToolResult(FOUND)}
    caps = Caps(max_tool_calls=1) if exit_ != "wall" else Caps(max_wall_clock_s=600)
    wall = 999 if exit_ == "wall" else 1

    async def run():
        async for _ in loop._dispatch_tool_calls(calls, SimpleNamespace(ns="work"), SimpleNamespace(trace_id="t"), "/tmp", caps, 0.0, "span",
                                                 attached, lambda: wall, None, dict(done), dict(done)):
            pass

    asyncio.run(run())
    return loop.events[1:]


@pytest.mark.parametrize("exit_", ["capped", "budget_exceeded", "wall"])
def test_a_budget_exit_shows_the_reads_the_group_already_ran_before_it_closes_the_rest(monkeypatch, exit_):
    """A read that came back is a call performed: the exit shows it before anything says the calls left did not run."""
    after = _group_past(monkeypatch, exit_=exit_)
    assert after[:2] == [("ran", "s1"), ("ran", "s2")], after
    assert after[2:] == ([("closed", "steps_spent")] if exit_ == "capped" else [("terminal", "budget_exceeded")]), after
