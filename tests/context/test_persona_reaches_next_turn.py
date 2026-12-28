"""An owner's edit to PERSONA.md reaches the very next turn."""

from __future__ import annotations

import asyncio

import pytest

from tests.doubles import fresh_db
from core.agent.loop import run as run_mod
from core.agent.loop.run import RunRequest
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.sessions import store as sessions_mod
from core.types import new_id

PAYROLL = "The quarterly payroll reconciliation runs on the fifteenth; Dana signs it off."
LINE = "Answer like a ship's captain, brief and unbothered."
OTHER = "Answer like a librarian, in whispers."
PICKED = ("openai", "gpt-4o")
LOCAL = ("ollama-local", "qwen2.5:7b-instruct")


@pytest.fixture()
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    notes = tmp_path / "memory" / "memory"
    notes.mkdir(parents=True)
    (notes / "payroll.md").write_text(
        f"# Payroll\n\n- {PAYROLL} — you, chat, 2026-01-01\n", encoding="utf-8")
    conn = fresh_db(tmp_path / "t.db")
    index_mod.reindex(conn)
    yield conn
    conn.close()


@pytest.fixture()
def turns(monkeypatch):
    seen: list[str] = []

    async def fake_provider(task, route, ctx, sink, *, conn=None, on_event=None, on_wait=None,
                            messages=None, approved_call=None, prior=(),
                            budget_remaining_usd=None, unattended=False, influenced_by=()):
        seen.append(ctx.system_prompt or "")
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", fake_provider)
    return seen


def chat(conn, session_id, picked=PICKED):
    return asyncio.run(run_mod.execute_task(conn, RunRequest(
        text="when does the payroll reconciliation run?", ns="work", interactive=True,
        source="chat", provider=picked, workdir_key=session_id)))


def owner_writes(conn, text):
    folder.write(conn, folder.PERSONA_FILE, text, actor="owner:api", trace_id=new_id())


@pytest.mark.parametrize("picked", [PICKED, LOCAL], ids=["billed", "local"])
def test_a_persona_line_changes_the_next_turns_identity_block(brain, turns, picked):
    session = sessions_mod.create(brain, ns="work").id
    owner_writes(brain, LINE)
    chat(brain, session, picked)
    owner_writes(brain, f"{LINE}\n{OTHER}")
    chat(brain, session, picked)

    first, second = turns
    assert LINE in first and OTHER not in first, "turn one did not carry the persona it started with"
    assert OTHER in second, "the owner's new persona line never reached the next turn"
    assert LINE in second
    identity = second.splitlines()[0]
    assert second.splitlines()[1:3] == [LINE, OTHER], (
        f"the persona is not right after the identity sentence ({identity!r})")


def test_a_persona_written_after_turn_one_reaches_turn_two(brain, turns):
    session = sessions_mod.create(brain, ns="work").id
    chat(brain, session)
    owner_writes(brain, LINE)
    chat(brain, session)
    assert LINE not in turns[0]
    assert LINE in turns[1], "a persona written mid-conversation never reached the next turn"


def test_an_edit_moves_the_prefix_once_and_then_it_holds_again(brain, turns):
    session = sessions_mod.create(brain, ns="work").id
    owner_writes(brain, LINE)
    chat(brain, session)
    owner_writes(brain, OTHER)
    chat(brain, session)
    chat(brain, session)
    chat(brain, session)
    assert turns[1] != turns[0]
    assert turns[2] == turns[1] == turns[3], "the prefix kept moving after the one edit"


def test_with_no_edit_turn_two_is_byte_identical_to_turn_one(brain, turns):
    """The negative control: prefix stability is unchanged when nobody touched PERSONA.md."""
    session = sessions_mod.create(brain, ns="work").id
    owner_writes(brain, LINE)
    chat(brain, session)
    chat(brain, session)
    chat(brain, session)
    assert LINE in turns[0]
    assert turns[0] == turns[1] == turns[2]


def test_with_no_persona_at_all_the_prefix_holds(brain, turns):
    session = sessions_mod.create(brain, ns="work").id
    chat(brain, session)
    chat(brain, session)
    assert turns[0] == turns[1]


def _strip_the_persona_row(conn, session):
    import json
    row = conn.execute("SELECT context_paths FROM sessions WHERE id = ?", (session,)).fetchone()
    kept = [n for n in json.loads(row[0]) if not str(n.get("path", "")).startswith("persona:")]
    assert len(kept) < len(json.loads(row[0])), "the pin carried no persona row to strip"
    with conn:
        conn.execute("UPDATE sessions SET context_paths = ? WHERE id = ?",
                     (json.dumps(kept), session))


def test_an_old_pin_with_no_persona_keeps_its_bytes(brain, turns):
    """Control: a conversation pinned before the row existed, whose owner has no persona, is not re-pinned."""
    session = sessions_mod.create(brain, ns="work").id
    chat(brain, session)
    _strip_the_persona_row(brain, session)
    chat(brain, session)
    assert turns[0] == turns[1]


def test_an_old_pin_picks_up_the_persona_once(brain, turns):
    """A conversation pinned before the row existed has no digest to compare."""
    session = sessions_mod.create(brain, ns="work").id
    chat(brain, session)
    _strip_the_persona_row(brain, session)
    owner_writes(brain, LINE)
    chat(brain, session)
    chat(brain, session)
    assert LINE not in turns[0] and LINE in turns[1]
    assert turns[1] == turns[2]


def test_a_bad_cap_edited_while_running_fails_the_turn_naming_its_key(
        brain, turns, tmp_path, monkeypatch):
    """Not an `ok` turn with the identity silently gone."""
    import json
    from pathlib import Path
    from core.security import rails

    doc = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
    doc["agent"]["persona_bytes"] = 0
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    rails.forget()
    with pytest.raises(rails.PolicyKeyError, match=r"agent\.persona_bytes"):
        asyncio.run(run_mod.execute_task(brain, RunRequest(
            text="when does the payroll reconciliation run?", ns="work", provider=PICKED)))
    assert turns == [], "a turn ran with no identity"
