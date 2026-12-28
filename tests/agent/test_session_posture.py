"""A session's posture, from the sentinel's answers to the access row of a memory tool call."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.agent import parallel as loopreads
from core.agent import toolbox
from core.agent.turn import AgentLoop
from core.cell import api as cell_api
from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.agent.loop import relay as relay_mod
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.outcome import RunRequest
from core.security import gateway_client as g
from core.security import posture as posture_mod
from core.security import turn as turn_mod
from core.security.posture import Posture
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task, now_ms
from tests.doubles import fresh_db, write_note
from tests.context.test_digest_prompt import brain, chat, turns  # noqa: F401  (fixtures and driver)
from tests.memory.test_memory import mem  # noqa: F401  (the fixture those tests run on)

RUN = "run-1"


def _rows(conn) -> list[tuple[str, str, str]]:
    return [(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT kind, turn, posture FROM memory_access ORDER BY id")]


def _answer(*, memory: bool, internet: bool) -> dict:
    return {"decision": "allow", "rule": "allowed", "reason": "", "version": 7,
            "posture": {"memory": memory, "internet": internet}}


# ---------------------------------------------------------------------- the sentinel's word ----


def test_a_decision_carries_the_posture_the_sentinel_sent_and_none_only_when_it_sent_none():
    sent = g._decoded_decision(_answer(memory=True, internet=False))
    clean = g._decoded_decision(_answer(memory=False, internet=False))
    silent = g._decoded_decision({"decision": "allow", "rule": "allowed", "version": 7})

    assert sent.posture == Posture(memory=True, internet=False)
    assert clean.posture == Posture(), "a clean session is a posture, not an absent one"
    assert silent.posture is None
    assert (sent.posture_memory, sent.posture_internet) == (True, False)


@pytest.mark.parametrize("sent", [
    {"memory": True}, {"internet": 1}, {"memory": False, "internet": "true"}, {"memory": None},
    {}])
def test_a_posture_that_is_not_a_literal_false_reads_as_set(sent):
    got = posture_mod.parse(sent)

    assert got.internet is (sent.get("internet") is not False)
    assert got.memory is (sent.get("memory") is not False)
    assert got.internet is True, "the memory rule keys on internet: malformed is never clean"


def test_a_posture_is_clean_only_when_both_flags_are_literal_false_and_none_is_unknown():
    assert posture_mod.parse({"memory": False, "internet": False}) == Posture()
    assert posture_mod.parse(None) is None and posture_mod.parse("clean") is None
    assert g._decoded_decision({"decision": "allow", "rule": "r"}).posture is None


def test_a_mint_names_its_session_and_hands_back_the_posture_it_was_answered_with(monkeypatch):
    bodies = []

    def answer(path, body, *, bearer, timeout_s=5.0):
        bodies.append(dict(body))
        return {"version": 7, "capability": "cap-1", "posture": {"memory": True, "internet": True}}

    monkeypatch.setattr(turn_mod, "_post", answer)
    monkeypatch.setattr(g, "_standing_bearer", lambda: "the-standing-token")

    cap = turn_mod.begin_turn("t-2", session_id="chat-1")
    plain = turn_mod.begin_turn("t-3")

    assert cap == "cap-1" and cap.posture == Posture(memory=True, internet=True)
    assert bodies[0] == {"trace_id": "t-2", "session_id": "chat-1"}
    assert bodies[1] == {"trace_id": "t-3"}, "a mint naming no session sends none"
    assert plain.posture == Posture(memory=True, internet=True)


# ----------------------------------------------------------------- the turn and its tool calls ----


def test_a_memory_tool_call_leaves_the_posture_it_ran_under_on_its_access_row(mem, tmp_path):  # noqa: F811
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Springfield — you, chat, 2026-01-01")

    def call(name, posture, **arguments):
        return toolbox.perform(name, arguments, conn=mem, ns="work", cwd=tmp_path, trace_id=RUN,
                               span_id=f"call-{name}", posture=posture)

    call("memory_read", Posture(memory=True, internet=True), path="MEMORY.md")
    call("memory_search", Posture(), query="Springfield")
    call("memory_write", Posture(internet=True), text="The ferry leaves at nine")

    assert _rows(mem) == [("read", "call-memory_read", "memory+internet"),
                          ("search", "call-memory_search", "clean"),
                          ("write", "call-memory_write", "internet")]


def test_reads_run_together_each_run_under_the_posture_of_their_own_answer(
        mem, monkeypatch):  # noqa: F811
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Springfield — you, chat, 2026-01-01")
    path = mem.execute("PRAGMA database_list").fetchone()[2]
    real = migrations.connect
    monkeypatch.setattr(migrations, "connect", lambda *a, **k: real(path))
    mem.commit()
    calls = [SimpleNamespace(name="memory_search", arguments={"query": "Springfield"}, id="call-a"),
             SimpleNamespace(name="memory_read", arguments={"path": "MEMORY.md"}, id="call-b")]
    decided = {"call-a": g._decoded_decision(_answer(memory=False, internet=False)),
               "call-b": g._decoded_decision(_answer(memory=True, internet=True))}

    loopreads.run_together(
        calls, SimpleNamespace(ns="work"), SimpleNamespace(trace_id=RUN), "/tmp", wall=30.0,
        client=None, model=None, conversation="", decided=decided)

    assert sorted(_rows(mem)) == [("read", "call-b", "memory+internet"), ("search", "call-a", "clean")]


class _Client:
    provider = "ollama-local"


def _loop(tmp_path):
    conn = fresh_db(tmp_path / "m.db")
    SqliteEventSink(conn).start_run("t-posture", "a task", "work", "cheap",
                                    "provider:ollama-local", Caps(), now_ms())
    return conn, AgentLoop(conn, client=_Client(), model="m")


@pytest.fixture
def performed(monkeypatch):
    """What `toolbox.perform` was handed, in place of running it."""
    seen = []

    def perform(name, arguments, **kwargs):
        seen.append(kwargs)
        return toolbox.ToolResult("ok", None)

    monkeypatch.setattr(toolbox, "perform", perform)
    return seen


def test_the_loop_hands_a_call_the_posture_of_its_own_authorize_answer(
        tmp_path, performed, monkeypatch):
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    conn, loop = _loop(tmp_path)
    asked = []

    def authorize(**kwargs):
        asked.append(kwargs["tool"])
        return g._decoded_decision(_answer(memory=True, internet=True))

    async def drive():
        call = SimpleNamespace(name="memory_read", arguments={"path": "MEMORY.md"}, id="c1")
        async for _ in loop._dispatch_tool_calls(
                [call], Task(prompt="x", ns="work"), Context(trace_id="t-posture"),
                Path(tmp_path), Caps(), time.monotonic(), "turn-span",
                SimpleNamespace(handles=lambda name: False, reads=frozenset()), lambda: 0.0, authorize, {}, {}):
            pass

    asyncio.run(drive())

    assert asked == ["memory_read"]
    assert performed[0]["posture"] == Posture(memory=True, internet=True)


@pytest.mark.parametrize("memory, internet, word", [
    (False, False, "clean"), (True, False, "memory"), (False, True, "internet"),
    (True, True, "memory+internet")])
def test_a_memory_call_the_sentinel_answered_never_leaves_a_row_without_a_posture(
        mem, tmp_path, monkeypatch, memory, internet, word):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")
    write_note("MEMORY.md", "# Memory\n\n- The owner lives in Springfield — you, chat, 2026-01-01")
    SqliteEventSink(mem).start_run("t-posture", "a task", "work", "cheap",
                                   "provider:ollama-local", Caps(), now_ms())
    loop = AgentLoop(mem, client=_Client(), model="m")

    async def drive():
        call = SimpleNamespace(name="memory_read", arguments={"path": "MEMORY.md"}, id="c1")
        async for _ in loop._dispatch_tool_calls(
                [call], Task(prompt="x", ns="work"), Context(trace_id="t-posture"),
                Path(tmp_path), Caps(), time.monotonic(), "turn-span",
                SimpleNamespace(handles=lambda name: False, reads=frozenset()), lambda: 0.0,
                lambda **kwargs: g._decoded_decision(_answer(memory=memory, internet=internet)),
                {}, {}):
            pass

    asyncio.run(drive())

    assert _rows(mem) == [("read", "c1", word)]


def test_a_resumed_call_runs_under_the_posture_its_second_authorize_answered(
        tmp_path, performed, monkeypatch):
    conn, loop = _loop(tmp_path)
    loop.approved_call = {"span_id": "c1", "tool": "memory_write", "ns": "work",
                          "arguments": {"text": "The ferry leaves at nine"}}

    def authorize(**kwargs):
        return g._decoded_decision(_answer(memory=False, internet=True))

    async def drive():
        async for _ in loop._execute_approved_call(
                Task(prompt="x", ns="work"), Context(trace_id="t-posture"), Caps(),
                time.monotonic(), Path(tmp_path), authorize,
                SimpleNamespace(handles=lambda name: False, reads=frozenset(), expect=lambda name, room: None)):
            pass

    asyncio.run(drive())

    assert performed[0]["posture"] == Posture(memory=False, internet=True)


# --------------------------------------------------------------- the console, the room, the turn ----


def test_the_console_hands_the_mints_posture_to_the_room_and_the_room_to_the_turn(
        tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    fresh_db(tmp_path / "openassist.db").close()
    sent, minted = [], []

    def begin(trace_id, **kwargs):
        minted.append(kwargs)
        cap = turn_mod.Capability("cap-1")
        cap.posture = Posture(memory=False, internet=True)
        return cap

    def post_turn(request, **kwargs):
        sent.append(kwargs)
        raise cell_client.CellUnavailable("this test stops at the post")

    monkeypatch.setattr(turn_mod, "begin_turn", begin)
    monkeypatch.setattr(cell_client, "post_turn", post_turn)
    relay_mod.launch_in_the_room(
        tmp_path / "openassist.db", RunRequest(text="hi", trace_id="t-relay", dry_run=True),
        conversation_id="chat-1").result(timeout=10)

    assert minted[0]["session_id"] == "chat-1"
    assert sent[0]["posture"] == {"memory": False, "internet": True}


def test_post_turn_carries_the_posture_and_the_rooms_turn_starts_from_it(monkeypatch):
    bodies = []

    class Answer:
        def read(self):
            return b'{"accepted": true}'

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("urllib.request.urlopen",
                        lambda call, timeout: bodies.append(call.data) or Answer())
    cell_client.post_turn({"text": "hi"}, capability="cap",
                          posture={"memory": False, "internet": True})
    cell_client.post_turn({"text": "hi"}, capability="cap")

    import json
    assert json.loads(bodies[0])["posture"] == {"memory": False, "internet": True}
    assert json.loads(bodies[1])["posture"] is None

    seen = []
    monkeypatch.setenv(cell_api.CELL_TOKEN_ENV, "t")
    monkeypatch.setattr(cell_api.runbus_mod, "launch",
                        lambda *a, **k: seen.append(posture_mod.at_turn_start()))
    app = __import__("fastapi").FastAPI()
    app.include_router(cell_api.build_router())
    TestClient(app).post("/turn", headers={"Authorization": "Bearer t"},
                         json={"request": {"text": "hi", "trace_id": "t-1"}, "capability": "cap",
                               "posture": {"memory": True, "internet": True}})
    assert seen == [Posture(memory=True, internet=True)]
    assert posture_mod.at_turn_start() is None, "the posture does not outlive the call it was set for"


def test_the_host_lane_mints_its_own_and_the_turn_starts_from_what_it_was_answered(
        tmp_path, monkeypatch):
    minted = []

    def begin(trace_id, **kwargs):
        minted.append(kwargs)
        cap = turn_mod.Capability("cap-1")
        cap.posture = Posture(memory=True)
        return cap

    monkeypatch.setattr(turn_mod, "begin_turn", begin)
    ctx, end = turn_mod.enter_for_launch("t-1", session_id="chat-1")

    assert minted[0]["session_id"] == "chat-1"
    assert ctx.run(posture_mod.at_turn_start) == Posture(memory=True)
    assert posture_mod.at_turn_start() is None

    seen = []

    def stop(trace_id, **kwargs):
        seen.append(kwargs)
        raise RuntimeError("this test stops at the mint")

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")
    session = sessions_mod.create(conn, title="chat").id
    conn.close()
    monkeypatch.setattr(turn_mod, "enter_for_launch", stop)
    with pytest.raises(RuntimeError):
        runbus_mod.launch(tmp_path / "openassist.db",
                          RunRequest(text="hi", trace_id="t-2", dry_run=True),
                          conversation_id=session)
    assert seen[0]["session_id"] == session


def test_a_resumed_run_restates_the_conversation_it_belongs_to(tmp_path, monkeypatch):
    conn = fresh_db(tmp_path / "m.db")
    session = sessions_mod.create(conn, title="chat").id
    SqliteEventSink(conn).start_run("t-resume", "a task", "work", "cheap", "provider:ollama-local",
                                    Caps(), now_ms())
    conn.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = 't-resume'", (session,))
    conn.commit()
    minted = []

    def begin(trace_id, **kwargs):
        minted.append(kwargs)
        return turn_mod.Capability("cap-1")

    async def resumed(conn, trace_id, here=False):
        return "resumed"

    monkeypatch.setattr(turn_mod, "begin_turn", begin)
    monkeypatch.setattr(relay_mod.resume_mod, "resume_run", resumed)
    asyncio.run(relay_mod.resume_anywhere(conn, "t-resume"))

    assert minted[0]["session_id"] == session


def test_the_digest_row_carries_the_posture_the_sentinel_gave_the_turn_at_its_start(brain, turns):  # noqa: F811
    session = sessions_mod.create(brain, ns="work").id
    with posture_mod.use(Posture(memory=False, internet=True)):
        chat(brain, "What is the library return window?", session)
    chat(brain, "What is the library return window?", session)

    rows = [brain.execute("SELECT posture FROM memory_access WHERE run = ? AND tool = 'digest'",
                          (turn["trace_id"],)).fetchone()[0] for turn in turns]
    assert rows == ["internet", ""], "a turn the sentinel gave no posture is not written clean"
