"""Whether a turn's words are kept: the owner's lever `retention.days`, the table behind it, the trace that reads it."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.agent.turn import AgentLoop
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.inference.model import ChatResult, ToolCall
from core.views.reads.trace import steps_of
from core.security.gateway_client import Decision
from core.settings import retention
from core.settings import store as settings_mod
from core.types import Caps, Context, Event, Task

pytestmark = pytest.mark.usefixtures("host_lane")

SECRET = "sk-live-0123456789abcdefABCDEF"


class Scripted:
    provider = "ollama"

    def __init__(self, *turns):
        self.turns = list(turns)
        self.seen: list[list[dict]] = []

    def chat(self, messages, *, model, **_kw):
        self.seen.append([dict(m) for m in messages])
        return self.turns.pop(0)


def _reply(text="", *calls):
    return ChatResult(text=text, model="qwen2.5:7b-instruct", provider="ollama", tokens_in=20,
                      tokens_out=8,
                      tool_calls=tuple(ToolCall(id=i, name=n, arguments=a) for i, n, a in calls))


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **kw: Decision("allow", "allowed", "ok"))
    c = migrations.connect(tmp_path / "m.db")
    migrations.migrate(c)
    return c


def _turn(conn, client, trace_id="t-kept"):
    """One turn through the real loop and the real sink; the trace read back."""
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "ask", "memory", "cheap", "agent", Caps(), 1, raw_prompt="ask")

    async def go():
        loop = AgentLoop(conn, client=client)
        return [e async for e in loop.run_task(Task(prompt="ask", ns="memory"),
                                               Context(trace_id=trace_id), Caps())]

    for event in asyncio.run(go()):
        sink.emit(event)
    sink.finish_run(trace_id, "ok", 2, "done")
    return steps_of(conn, trace_id)["steps"]


def _text_rows(conn):
    return conn.execute("SELECT * FROM call_text").fetchall()


def test_with_the_lever_off_a_turn_stores_no_text_and_its_trace_says_so(conn):
    steps = _turn(conn, Scripted(_reply("the answer")))
    assert _text_rows(conn) == []
    call = next(s for s in steps if s["kind"] == "model_call")
    assert not {"request", "response"} & set(call)
    assert call["retention"] == "retention off: text not stored"
    prompt = steps[0]
    assert "system" not in prompt and prompt["retention"] == "retention off: text not stored"


def test_with_seven_days_the_trace_returns_the_composed_prompt_and_each_calls_text(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    client = Scripted(_reply("", ("call_1", "memory_search", {"query": "boat"})),
                      _reply("the answer"))
    steps = _turn(conn, client)
    calls = [s for s in steps if s["kind"] == "model_call"]
    assert len(_text_rows(conn)) == len(calls) == 2
    assert all("retention" not in c for c in calls) and "retention" not in steps[0]
    assert steps[0]["system"] == client.seen[0][0]["content"] and steps[0]["system"]
    assert calls[1]["response"] == "the answer"
    first = json.loads(calls[0]["request"])
    assert first[-1] == {"role": "user", "content": "ask"}
    # the second call was sent the tool's result, and its stored request says so
    assert any(m.get("role") == "tool" for m in json.loads(calls[1]["request"]))


def test_a_secret_redacted_in_the_tool_inputs_is_redacted_in_the_stored_text(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    args = {"query": f"api_key={SECRET}"}
    client = Scripted(_reply("", ("call_1", "memory_search", args)), _reply("done"))
    steps = _turn(conn, client)
    # CONTROL: the model really was sent the secret, and it is in the tool input as the model
    # wrote it, so a redaction that never ran would leave it in the stored text.
    assert SECRET in json.dumps(client.seen[1])
    assert SECRET not in conn.execute("SELECT input FROM tool_inputs").fetchone()[0]
    stored = " ".join(str(v) for row in _text_rows(conn) for v in tuple(row))
    assert SECRET not in stored and "[redacted]" in stored
    calls = [s for s in steps if s["kind"] == "model_call"]
    assert SECRET not in json.dumps([(c["request"], c["response"]) for c in calls])


def test_switching_the_lever_off_again_stops_new_writes(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    _turn(conn, Scripted(_reply("one")), trace_id="t-on")
    kept = len(_text_rows(conn))
    settings_mod.set_value(conn, "retention.days", 0)
    _turn(conn, Scripted(_reply("two")), trace_id="t-off")
    assert len(_text_rows(conn)) == kept


def test_a_value_above_the_ceiling_is_kept_as_typed_and_used_as_the_ceiling(conn):
    settings_mod.set_value(conn, "retention.days", retention.CEILING + 50)
    assert retention.days(conn) == retention.CEILING
    row = next(r for r in settings_mod.describe(conn)["settings"] if r["key"] == "retention.days")
    assert row["value"] == retention.CEILING + 50 and "retention_days_max" in row["inert"]
    assert row["choices"] == [str(d) for d in retention.options()]


def test_an_unreadable_store_reads_as_off(tmp_path):
    bare = migrations.connect(tmp_path / "bare.db")
    assert retention.days(bare) == 0 and retention.days(None) == 0


def test_a_terminal_row_carries_no_retention_line_with_retention_on(conn):
    settings_mod.set_value(conn, "retention.days", 7)
    sink = SqliteEventSink(conn)
    sink.start_run("t-cap", "ask", "memory", "cheap", "agent", Caps(max_tokens=10), 1,
                   raw_prompt="ask")

    async def go():
        # A model that asks for a tool past a budget of 10 units (one call weighs 28), and again in the one wrap-up call it is given, is not answering: the run ends `budget_exceeded`.
        loop = AgentLoop(conn, client=Scripted(_reply("x " * 50, ("c1", "memory_search", {"query": "x"})), _reply("x " * 50, ("c2", "memory_search", {"query": "x"}))))
        return [e async for e in loop.run_task(Task(prompt="ask", ns="memory"),
                                               Context(trace_id="t-cap"), Caps(max_tokens=10))]

    for event in asyncio.run(go()):
        sink.emit(event)
    sink.finish_run("t-cap", "budget_exceeded", 2, "")
    steps = steps_of(conn, "t-cap")["steps"]
    terminal = [s for s in steps if s["kind"] == "model_call" and s["status"] == "budget_exceeded"]
    assert terminal and all("retention" not in s for s in terminal)
    assert "retention" not in steps[0] or steps[0]["retention"] != "retention off: text not stored"


def test_a_run_that_ends_before_its_first_call_carries_no_retention_line(conn):
    """The prompt step's line comes from the first real call; with none, there is no claim."""
    settings_mod.set_value(conn, "retention.days", 7)
    sink = SqliteEventSink(conn)
    sink.start_run("t-none", "ask", "memory", "cheap", "agent", Caps(max_tokens=10), 1,
                   raw_prompt="ask")
    sink.emit(Event(trace_id="t-none", span_id="s-none", kind="model_call", ts=2,
                    status="budget_exceeded"))
    sink.finish_run("t-none", "budget_exceeded", 3, "")
    steps = steps_of(conn, "t-none")["steps"]
    assert steps[0]["kind"] == "prompt" and "retention" not in steps[0]
