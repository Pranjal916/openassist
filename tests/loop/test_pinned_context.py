"""A conversation's prefix must not move, and it must not cost the conversation anything."""

from __future__ import annotations

import asyncio

import pytest

from core.agent.loop import run as run_mod
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db
from core.memory.adapters import index as index_mod
from core.agent.loop.run import RunRequest

# Two notes with no vocabulary in common, so a query can select one and not the other and
# the test is about the pinning rather than about the ranker's tie-breaks.
PAYROLL = "The quarterly payroll reconciliation runs on the fifteenth; Dana signs it off."
MATTRESS = "The air mattress lives in the attic rafters and needs a new foot pump."
#: The head of `MEMORY.md`: the one note the system block carries, in every chat.
HOMETOWN = "The owner lives in Springfield."


@pytest.fixture()
def brain(tmp_path, monkeypatch):
    """A memory folder with two notes, indexed."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    notes = tmp_path / "memory" / "memory"
    notes.mkdir(parents=True)
    (tmp_path / "memory" / "MEMORY.md").write_text(f"# Memory\n\n- {HOMETOWN} — you, chat, 2026-01-01\n")
    (notes / "payroll.md").write_text(
        f"# Payroll\n\n- {PAYROLL} — you, chat, 2026-01-01\n", encoding="utf-8")
    (notes / "mattress.md").write_text(
        f"# Mattress\n\n- {MATTRESS} — you, chat, 2026-01-01\n", encoding="utf-8")

    conn = fresh_db(tmp_path / "t.db")
    index_mod.reindex(conn)
    yield conn
    conn.close()


#: The row the turns below are answered on: a billed lane, where a moved prefix costs money.
PICKED = ("openai", "gpt-4o")


@pytest.fixture()
def turns(monkeypatch):
    """Capture what each billed turn was actually given. Returns a list of dicts."""
    seen: list[dict] = []

    async def fake_provider(task, route, ctx, sink, *, conn=None, on_event=None, on_wait=None,
                            messages=None, approved_call=None, prior=(),
                            budget_remaining_usd=None, unattended=False, influenced_by=()):
        seen.append({"system_prompt": ctx.system_prompt or "", "prompt": task.prompt, "context": task.context})
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", fake_provider)
    return seen


def chat(conn, text: str, session_id: str):
    return asyncio.run(run_mod.execute_task(conn, RunRequest(
        text=text, ns="work", interactive=True, source="chat", provider=PICKED,
        workdir_key=session_id)))


# --- the cost half -------------------------------------------------------------------


def test_the_second_turn_sends_the_first_turns_bytes_exactly(brain, turns):
    """The whole fix in one assertion. Not "similar", not "starts with" — identical."""
    session = sessions_mod.create(brain, ns="work").id

    chat(brain, "when does the payroll reconciliation run?", session)
    chat(brain, "where is the air mattress kept?", session)

    assert len(turns) == 2
    assert turns[0]["system_prompt"], "the first turn built no prefix at all"
    assert PAYROLL in turns[0]["context"], "turn 1 did not retrieve what it asked for"
    assert PAYROLL not in turns[0]["system_prompt"], "a hit went into the system block, which is the same in every chat"
    assert turns[1]["system_prompt"] == turns[0]["system_prompt"]


def test_the_pin_survives_a_third_and_fourth_turn(brain, turns):
    """Pinning at turn 1 and drifting at turn 3 would look fine in a two-turn test and
    cost real money in the conversations the owner actually has."""
    session = sessions_mod.create(brain, ns="work").id
    for i, q in enumerate(["payroll please", "who signs it", "the mattress?", "which attic"]):
        chat(brain, q, session)

    assert len({t["system_prompt"] for t in turns}) == 1, "the prefix drifted mid-conversation"


def test_a_one_shot_run_is_untouched(brain, turns):
    """`openassist run` and every scheduled job have no conversation."""
    asyncio.run(run_mod.execute_task(brain, RunRequest(
        text="when does the payroll reconciliation run?", ns="work", provider=PICKED)))

    assert turns and turns[0]["system_prompt"]
    assert brain.execute("SELECT COUNT(*) FROM sessions WHERE context_block IS NOT NULL"
                         ).fetchone()[0] == 0


# --- the quality half: "don't come down" ---------------------------------------------


def test_a_note_that_becomes_relevant_at_turn_two_still_reaches_the_model(
        brain, turns):
    """THE TEST THIS SPRINT COULD FAIL ON."""
    session = sessions_mod.create(brain, ns="work").id

    chat(brain, "when does the payroll reconciliation run?", session)
    chat(brain, "where is the air mattress kept?", session)

    assert MATTRESS in turns[1]["context"], "a newly relevant note never reached the model"
    assert MATTRESS not in turns[1]["system_prompt"], 'the new note went into the prefix'
    assert turns[1]["system_prompt"] == turns[0]["system_prompt"]


def test_a_note_already_in_the_pin_is_not_sent_twice(brain, turns):
    """The supplement's budget belongs to notes the model cannot already see: the head of `MEMORY.md` is in the prefix."""
    session = sessions_mod.create(brain, ns="work").id

    chat(brain, "when does the payroll reconciliation run?", session)
    chat(brain, "remind me where the owner lives, in Springfield", session)

    assert HOMETOWN in turns[1]["system_prompt"], "the head did not carry the note"
    assert HOMETOWN not in turns[1]["context"], "a pinned note was repeated in the suffix, paying twice for one note"


def test_a_hit_is_sent_again_when_the_question_comes_back_to_it(brain, turns):
    """A suffix is not kept in the transcript, so a later question about the same note is handed it again."""
    session = sessions_mod.create(brain, ns="work").id

    chat(brain, "when does the payroll reconciliation run?", session)
    chat(brain, "remind me about the payroll reconciliation again", session)

    assert PAYROLL in turns[0]["context"] and PAYROLL in turns[1]["context"]


def test_a_second_claim_from_an_already_pinned_file_still_reaches_a_later_turn(
        tmp_path, monkeypatch, turns):
    """The pinned exclusion is CLAIM-level, not file-level."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    notes = tmp_path / "memory" / "memory"
    notes.mkdir(parents=True)
    (tmp_path / "memory" / "MEMORY.md").write_text(f"# Memory\n\n- {HOMETOWN} — you, chat, 2026-01-01\n")
    first = "The espresso machine at the office needs new filters every month."
    second = "The conference room projector remote takes AAA batteries."
    (notes / "office.md").write_text(
        f"# Office\n\n- {first} — you, chat, 2026-01-01\n"
        f"- {second} — you, chat, 2026-01-01\n", encoding="utf-8")

    conn = fresh_db(tmp_path / "t.db")
    index_mod.reindex(conn)

    session = sessions_mod.create(conn, ns="work").id
    chat(conn, "when do the espresso machine's filters need replacing?", session)
    chat(conn, "what batteries does the projector remote use?", session)
    conn.close()

    assert first in turns[0]["context"], "turn 1 did not hand over the first claim"
    assert second in turns[1]["context"], 'a second claim from the same already-pinned file never reached a later turn'
    assert second not in turns[1]["system_prompt"], 'the new claim went into the frozen prefix rather than the suffix'


def test_a_pinned_claim_is_still_recorded_when_a_fresh_hit_arrives(tmp_path, monkeypatch, turns):
    """`runs.memory_used` must carry BOTH what the frozen prefix still holds (`reason: "pinned"`, the head of `MEMORY.md`)
    and the fresh hit (`reason: "hit"`): the record is what the model could see, and the prefix is in front of it."""
    import json

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    notes = tmp_path / "memory" / "memory"
    notes.mkdir(parents=True)
    (tmp_path / "memory" / "MEMORY.md").write_text(f"# Memory\n\n- {HOMETOWN} — you, chat, 2026-01-01\n")
    second = "The conference room projector remote takes AAA batteries."
    (notes / "office.md").write_text(f"# Office\n\n- {second} — you, chat, 2026-01-01\n", encoding="utf-8")

    conn = fresh_db(tmp_path / "t.db")
    index_mod.reindex(conn)

    session = sessions_mod.create(conn, ns="work").id
    chat(conn, "when is the office party?", session)
    outcome2 = chat(conn, "what batteries does the projector remote use?", session)

    used = json.loads(conn.execute(
        "SELECT memory_used FROM runs WHERE trace_id = ?",
        (outcome2.trace_id,)).fetchone()[0] or "[]")
    conn.close()

    assert HOMETOWN in turns[1]["system_prompt"]
    assert any(m.get("path") == "MEMORY.md" and m.get("reason") == "pinned" for m in used), (
        f"the pinned head vanished from memory_used — recorded: {used}")
    assert any(m.get("claim") == second and m.get("reason") == "hit" for m in used), (
        "the fresh hit itself must still be recorded")


def test_the_question_is_the_owners_message_and_the_notes_are_not_part_of_it(brain, turns):
    """The notes are handed over beside the question as the result of a call the system made (`Task.context`), never inside the owner's message."""
    session = sessions_mod.create(brain, ns="work").id
    chat(brain, "payroll please", session)
    chat(brain, "where is the air mattress kept?", session)

    assert turns[1]["prompt"] == "where is the air mattress kept?"
    assert MATTRESS in turns[1]["context"] and MATTRESS not in turns[1]["prompt"]


def test_the_run_row_records_the_notes_the_model_could_see(brain, turns):
    """`memory_used` answers 'could this run have seen that note?' after the notes have changed."""
    session = sessions_mod.create(brain, ns="work").id
    chat(brain, "when does the payroll reconciliation run?", session)
    outcome = chat(brain, "where is the air mattress kept?", session)

    used = brain.execute("SELECT memory_used FROM runs WHERE trace_id = ?",
                         (outcome.trace_id,)).fetchone()[0]
    assert "MEMORY.md" in used, "the pinned note vanished from the run's provenance"
    assert "mattress.md" in used


def test_a_later_turns_top_up_is_bounded_smaller_than_the_first_turns_block(
        brain, turns):
    """A suffix lands in the transcript, and the transcript is cumulative."""
    from core.memory.app import retrieval as retrieval_mod

    session = sessions_mod.create(brain, ns="work").id
    chat(brain, "when does the payroll reconciliation run?", session)
    chat(brain, "where is the air mattress kept?", session)

    # The suffix on turn 2 is the part appended after the question; it must not be able to exceed the smaller
    # budget however large the retrieved notes are.
    suffix = turns[1]["context"]
    bound = retrieval_mod.CLAIMS_LIMIT * (retrieval_mod.CLAIM_BYTES + 200) + 1024
    assert len(suffix) <= bound, f'a turn added {len(suffix):,} bytes to a transcript that carries them forever'
    assert MATTRESS in turns[1]["context"], "the cap starved the turn of the note it needed"
