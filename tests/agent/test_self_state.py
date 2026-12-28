"""The tool that answers "what are you doing right now"."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.doubles import fresh_db


TOKEN = "self-state-token"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp_path / "brains"))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    yield TestClient(create_app(db_path)), conn, tmp_path
    conn.close()


def _a_run(conn, trace_id: str, ns: str = "work") -> None:
    from core.types import now_ms

    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "what models are running", ns, "hard", "claude_code", now_ms(), "running"))
    conn.commit()


# ------------------------------------------------------------ what it actually says --


def test_it_names_the_chat_model_and_what_the_machine_lists(monkeypatch):
    from core.inference import modelcache
    from core.agent import selfstate as selfstate
    from tests.doubles import use_scripted_model

    use_scripted_model(monkeypatch, lambda: None)
    monkeypatch.setattr(modelcache, "models_for",
                        lambda slug, *a, **k: ("nomic-embed-text", "qwen2.5:7b-instruct"))
    said = "\n".join(selfstate._models_section())

    assert "chat chain (used when a chat has no model picked): ollama-local/qwen2.5:7b-instruct" in said
    assert "ollama-local lists: nomic-embed-text, qwen2.5:7b-instruct" in said


def test_a_failing_probe_does_not_take_the_whole_read_down(wired, monkeypatch):
    """A failing section says so instead of raising: the tool is most needed when something is broken."""
    from core.agent import selfstate as selfstate

    _, conn, _ = wired

    def _boom():
        raise RuntimeError("settings exploded")

    monkeypatch.setattr(selfstate, "_models_section", _boom)
    said = selfstate.describe(conn)
    assert "a probe failed: RuntimeError" in said


PRICE_RULE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "price-rule.json"


def test_what_a_turn_cost_is_one_rule_with_the_pages_and_never_a_false_zero(wired):
    from core.agent import selfstate
    from core.cost import pricestate
    from core.sessions import store as sessions_mod
    from core.types import new_id

    _, conn, _ = wired
    rows = json.loads(PRICE_RULE.read_text(encoding="utf-8"))["rows"]
    chat = sessions_mod.create(conn, title="what did that cost")
    for trace, started in (("t-before", 1), ("t-now", 2)):
        _a_run(conn, trace)
        conn.execute("UPDATE runs SET conversation_id = ?, started_ts = ? WHERE trace_id = ?", (chat.id, started, trace))
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, parent_trace_id) "
                 "VALUES ('t-task', 'read the logs', 'work', 'hard', 'x', 1, 'ok', ?, 't-before')", (chat.id,))

    def emit(trace: str, row: dict) -> None:
        conn.execute("INSERT INTO events (trace_id, span_id, kind, provider, model, status, on_machine, cost, tokens_in, cache_read, tokens_out) "
                     "VALUES (?,?,'model_call',?,?,?,?,?,?,?,?)", (trace, new_id(), *(row[k] for k in (
                         "provider", "model", "status", "on_machine", "cost", "tokens_in", "cache_read", "tokens_out"))))

    for n, row in enumerate(rows):
        emit(f"t-alone-{n}", row)
        emit("t-task", row)
    for case in ("stayed on this machine", "the stamp of a task's resume"):
        emit("t-now", next(row for row in rows if row["case"] == case))
    conn.commit()

    for n, row in enumerate(rows):
        alone = pricestate.read(conn, "e.trace_id = ?", (f"t-alone-{n}",))[""]
        assert (alone["price"], alone["calls"], alone["free"], alone["unsaid"]) == (
            row["price"], int(row["made"]), int(row["no_price"] == "free"), int(row["no_price"] == "unsaid")), row["case"]

    said = selfstate.describe(conn, trace_id="t-now")
    assert ("the turn before this one, with any background tasks it started: 21,000 input tokens (16,200 of them read from the cache), 5,236 output tokens, "
            "6 model calls; cost $0.0007 for the priced calls; 2 calls not priced (sent to an endpoint declared free of charge, so no price is recorded; "
            "the tokens are real); 1 call not priced (no price is recorded, and where it ran is not recorded either)") in said, said
    assert ("this turn so far, with any background tasks it started: 900 input tokens (0 of them read from the cache), 40 output tokens, 1 model call; "
            "cost $0 (every call ran on this machine)") in said, said
    assert "this whole chat so far: 21,900 input tokens (16,200 of them read from the cache), 5,276 output tokens, 7 model calls; cost $0.0007" in said, said


# -------------------------------------------------------------------- the two lanes --


# ---------------------------------------- reasoning survives a reload --


def test_a_reloaded_conversation_still_carries_its_reasoning(wired):
    from core.sessions import store as sessions_mod
    from core.types import now_ms

    client, conn, _ = wired
    session = sessions_mod.create(conn, title="reload me")
    _a_run(conn, "trace-think")
    conn.execute("UPDATE runs SET conversation_id = ? WHERE trace_id = ?",
                 (session.id, "trace-think"))
    sessions_mod.append(conn, session.id, "user", "why?")
    sessions_mod.append(conn, session.id, "assistant", "because.", trace_id="trace-think")
    for seq, text in enumerate(("first I considered", "then I decided")):
        conn.execute("INSERT INTO thinking (trace_id, span_id, seq, ts, text) "
                     "VALUES (?,?,?,?,?)", ("trace-think", "span-1", seq, now_ms(), text))
    conn.commit()

    body = client.get(f"/api/v1/sessions/{session.id}").json()
    turns = {m["role"]: m for m in body["messages"]}
    assert turns["assistant"]["thinking"] == ["first I considered", "then I decided"], (
        "a reloaded conversation lost the reasoning the database still holds")
    # IN ARRIVAL ORDER, because a turn thinks several times before it speaks and shuffled
    # reasoning reads as a different thought than the one the model had.
    assert turns["user"]["thinking"] == [], "a user message was given reasoning"


def test_a_message_with_no_run_costs_no_query(wired):
    from core.sessions import store as sessions_mod

    _, conn, _ = wired
    session = sessions_mod.create(conn, title="no runs here")
    sessions_mod.append(conn, session.id, "user", "hello")
    assert all(m.thinking == [] for m in sessions_mod.messages_of(conn, session.id))


def test_a_chats_own_pick_is_who_answers_not_the_settings_chain(wired, monkeypatch):
    """system_state names the chat's picked model as the one answering, and the settings chain only as the fallback."""
    from core.agent import toolbox as tools_mod
    from core.config import routing as dial_mod
    from core.inference import modelcache

    _, conn, tmp_path = wired
    monkeypatch.setattr(dial_mod.Dial, "model_chain",
                        lambda self, role: (("custom", "claude/haiku"), ("ollama-local", "qwen2.5:7b-instruct")))
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ())
    _a_run(conn, "trace-pick")
    conn.execute("UPDATE runs SET route = ?, model = ? WHERE trace_id = ?",
                 (json.dumps({"model": "claude/opus", "chain": [], "reason": "you picked claude/opus on custom"}), "claude/opus", "trace-pick"))
    conn.commit()

    class _Picked:
        provider = "custom"

    said = tools_mod.execute("system_state", {}, conn=conn, ns="work", cwd=tmp_path,
                             client=_Picked(), model="claude/opus", trace_id="trace-pick")
    first = said.splitlines()[0]
    assert first.startswith("answering this chat now: claude/opus on custom") and "qwen" not in first, said
    assert "custom/claude/haiku → ollama-local/qwen2.5:7b-instruct" in said


def test_system_state_is_allowed_and_never_pauses():
    """The read is on the allow list and in neither the irreversible nor the network list."""
    policy = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
    assert "system_state" in set(policy["allow"])
    assert "system_state" not in policy.get("irreversible_tools", []) + policy.get("network_tools", [])
