"""A conversation's system prompt is pinned on every lane that has a provider, local included."""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.doubles import fresh_db
from core.agent.loop import run as run_mod
from core.agent.loop.run import RunRequest
from core.memory.adapters import index as index_mod
from core.sessions import store as sessions_mod

PAYROLL = "The quarterly payroll reconciliation runs on the fifteenth; Dana signs it off."
MATTRESS = "The air mattress lives in the attic rafters and needs a new foot pump."

LOCAL = ("ollama-local", "qwen2.5:7b-instruct")
BILLED = ("openai", "gpt-4o")


@pytest.fixture()
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    notes = tmp_path / "memory" / "memory"
    notes.mkdir(parents=True)
    (tmp_path / "memory" / "MEMORY.md").write_text("# Memory\n\n- The owner lives in Springfield — you, chat, 2026-01-01\n")
    (notes / "payroll.md").write_text(
        f"# Payroll\n\n- {PAYROLL} — you, chat, 2026-01-01\n", encoding="utf-8")
    (notes / "mattress.md").write_text(
        f"# Mattress\n\n- {MATTRESS} — you, chat, 2026-01-01\n", encoding="utf-8")
    conn = fresh_db(tmp_path / "t.db")
    index_mod.reindex(conn)
    yield conn
    conn.close()


@pytest.fixture()
def turns(monkeypatch):
    """What each turn's model call was given. Only the model call is a double."""
    seen: list[dict] = []

    async def fake_provider(task, route, ctx, sink, *, conn=None, on_event=None, on_wait=None,
                            messages=None, approved_call=None, prior=(),
                            budget_remaining_usd=None, unattended=False, influenced_by=()):
        seen.append({"system_prompt": ctx.system_prompt or "", "prompt": task.prompt, "context": task.context})
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", fake_provider)
    return seen


def chat(conn, text, session_id, picked, *, ns="work"):
    return asyncio.run(run_mod.execute_task(conn, RunRequest(
        text=text, ns=ns, interactive=True, source="chat", provider=picked,
        workdir_key=session_id)))


def two_turns(conn, picked, *, second_ns="work"):
    session = sessions_mod.create(conn, ns="work").id
    chat(conn, "when does the payroll reconciliation run?", session, picked)
    chat(conn, "where is the air mattress kept?", session, picked,
         ns=second_ns)
    return session


def test_local_lane_turn_two_reuses_turn_ones_system_message(brain, turns):
    two_turns(brain, LOCAL)

    assert len(turns) == 2
    assert PAYROLL in turns[0]["context"], "turn 1 did not retrieve the note it asked for"
    assert PAYROLL not in turns[0]["prompt"], "a note's words went into the owner's message"
    assert PAYROLL not in turns[0]["system_prompt"], "a hit went into the system block, which is the same in every chat"
    assert turns[1]["system_prompt"] == turns[0]["system_prompt"], "the local lane rebuilt turn 2's system prompt"


def test_local_lane_fresh_hit_arrives_as_supplement_not_prefix(brain, turns):
    """Pinning must not silence recall: turn 2's mattress note is handed over as the result of a call after the question."""
    two_turns(brain, LOCAL)

    assert MATTRESS in turns[1]["context"], "a newly relevant note never reached the local model"
    assert MATTRESS not in turns[1]["prompt"]
    assert MATTRESS not in turns[1]["system_prompt"], 'the new note went into the prefix'


def test_billed_lane_pin_is_unchanged(brain, turns):
    session = two_turns(brain, BILLED)

    assert turns[1]["system_prompt"] == turns[0]["system_prompt"]
    assert MATTRESS in turns[1]["context"]
    row = brain.execute(
        "SELECT context_block, context_paths, context_ns "
        "FROM sessions WHERE id = ?", (session,)).fetchone()
    assert row["context_block"] == turns[0]["system_prompt"]
    assert row["context_ns"] == "work"
    paths = json.loads(row["context_paths"])
    assert paths and all(set(p) >= {"ns", "path"} and p["ns"] == "work" for p in paths)
    assert any(p["path"] == "MEMORY.md" for p in paths)
    assert not any(p["path"].endswith("payroll.md") for p in paths), "a hit is not in the pinned prefix, so it is not pinned"


def test_the_local_lane_writes_the_same_shaped_row(brain, turns):
    session = two_turns(brain, LOCAL)

    row = brain.execute(
        "SELECT context_block, context_paths, context_ns FROM sessions WHERE id = ?",
        (session,)).fetchone()
    assert row["context_block"] == turns[0]["system_prompt"]
    assert row["context_ns"] == "work"
    assert any(p["path"] == "MEMORY.md" for p in json.loads(row["context_paths"]))


def test_a_different_brain_gets_its_own_block(brain, turns):
    """NEGATIVE CONTROL. Same conversation, other brain: the pin must not be replayed, so the other brain writes its own."""
    session = two_turns(brain, LOCAL, second_ns="other")

    assert MATTRESS in turns[1]["context"], "the other brain's turn retrieved nothing of its own"
    row = brain.execute("SELECT context_ns FROM sessions WHERE id = ?", (session,)).fetchone()
    assert row["context_ns"] == "other", "a conversation that moved to another brain kept the first brain's pin"


def test_an_adapter_with_no_provider_stays_unpinned():
    from core.inference import router as router_mod

    assert not router_mod.keeps_a_stable_prefix("claude-code")
    assert not router_mod.keeps_a_stable_prefix(None)
    assert router_mod.keeps_a_stable_prefix(router_mod.provider_adapter("ollama-local"))
    assert router_mod.keeps_a_stable_prefix(router_mod.provider_adapter("openai"))
