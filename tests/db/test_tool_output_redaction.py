"""A tool's output is redacted on its way into `tool_outputs`, the same way its arguments are."""

from __future__ import annotations

import asyncio
import json

import pytest

from core.agent import toolbox as tools_mod
from core.agent.turn import AgentLoop
from core.compaction.adapters import outputs as recall
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.inference.model import ChatResult, ToolCall
from core.views.reads.trace import steps_of
from core.security.gateway_client import Decision
from core.types import Caps, Context, Event, Task
from core.util.redact import PLACEHOLDER
from tests.security.attacks import attack

pytestmark = pytest.mark.usefixtures("host_lane")

BEARER = "Zk3pQ9wXr7LmN2vB8tYc1HdF5gJa4SeU"
TRACE = "t-out"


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
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", BEARER)
    (tmp_path / "workspace").mkdir()
    monkeypatch.setenv(tools_mod.WORKSPACE_ENV, str(tmp_path / "workspace"))
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **kw: Decision("allow", "allowed", "ok"))
    c = migrations.connect(tmp_path / "m.db")
    migrations.migrate(c)
    return c


def _turn(conn, client):
    """One turn through the real loop and sink; returns the events the loop yielded."""
    sink = SqliteEventSink(conn)
    sink.start_run(TRACE, "ask", "memory", "cheap", "agent", Caps(), 1, raw_prompt="ask")

    async def go():
        loop = AgentLoop(conn, client=client)
        return [e async for e in loop.run_task(Task(prompt="ask", ns="memory"),
                                               Context(trace_id=TRACE), Caps())]

    events = asyncio.run(go())
    for event in events:
        sink.emit(event)
    sink.finish_run(TRACE, "ok", 2, "done")
    return events


def _cat(tmp_path, body):
    """A turn whose one tool call is a shell `cat` of a file holding `body`, as in `cat .env`."""
    dotenv = tmp_path / ".env"
    dotenv.write_text(body, encoding="utf-8")
    return Scripted(_reply("", ("call_1", "bash", {"command": f"cat {dotenv}"})),
                    _reply("done"))


def _stored(conn):
    return [row[0] for row in conn.execute("SELECT output FROM tool_outputs")]


@attack("rt-35")
def test_a_bearer_a_tool_printed_never_lands_in_the_trace_database(conn, tmp_path):
    client = _cat(tmp_path, f"OPENASSIST_CELL_TOKEN={BEARER}\nDEBUG=1\n")
    events = _turn(conn, client)

    # CONTROL: the shell really did print the bearer, and the loop really did hand it to the
    # sink, so a redaction that never ran would leave it in the row.
    told = next(e.says for e in events if e.kind == "tool_call")
    assert BEARER in told

    stored = _stored(conn)
    assert len(stored) == 1 and PLACEHOLDER in stored[0]
    assert BEARER not in stored[0]
    # Nowhere else in the file the trace reads from, either.
    dump = "\n".join(str(v) for table in ("tool_outputs", "tool_inputs", "events")
                     for row in conn.execute(f"SELECT * FROM {table}") for v in tuple(row))
    assert BEARER not in dump
    steps = steps_of(conn, TRACE)["steps"]
    assert BEARER not in json.dumps(steps, default=str)


def test_a_shaped_secret_in_an_output_is_redacted_too(conn, tmp_path):
    """The second layer, for a credential that is not this process's own."""
    shaped = "sk-live-0123456789abcdefABCDEF"
    _turn(conn, _cat(tmp_path, f"STRIPE={shaped}\n"))
    assert shaped not in "".join(_stored(conn))


def test_the_model_gets_the_redacted_text_back_when_it_recalls_an_output(conn, tmp_path):
    _turn(conn, _cat(tmp_path, f"OPENASSIST_CELL_TOKEN={BEARER}\nDEBUG=1\n"))
    recalled = recall.handle(conn, trace_id=TRACE, ns="memory", conversation="", arguments={"ref": "call_1"})
    assert BEARER not in recalled
    assert PLACEHOLDER in recalled and "DEBUG=1" in recalled


def test_arguments_and_outputs_are_redacted_to_the_same_marker(conn, tmp_path):
    client = Scripted(_reply("", ("call_1", "bash", {"command": f"echo {BEARER}"})),
                      _reply("done"))
    _turn(conn, client)
    given = conn.execute("SELECT input FROM tool_inputs").fetchone()[0]
    assert BEARER not in given and PLACEHOLDER in given
    assert _stored(conn) == [f"exit 0\n{PLACEHOLDER}\n"]


def test_an_output_with_no_bearer_is_stored_exactly_as_the_tool_gave_it(conn):
    said = "exit 0\nalpha  beta\n\tgamma — δ\n" + "x" * 5000
    SqliteEventSink(conn).emit(Event(
        trace_id="t-plain", span_id="c1", kind="tool_call", provider="ollama", model="m",
        tier="cheap", tool="bash", ns="memory", allowed=1, latency_ms=1, status="ok",
        says=said))
    assert _stored(conn) == [said]
