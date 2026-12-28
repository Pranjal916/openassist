"""The relevance floor (`index.search_claims(rare_pct=…)`)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from core.agent.context import memory as loop_memory
from tests.doubles import fresh_db
from core.sessions import store as sessions_store
from core.memory.domain import caps as caps_mod
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "recall"
WEATHER = "What will the weather be like this week for a long drive?"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    memory = tmp_path / "memory"
    shutil.copytree(FIXTURE, memory)
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(memory))
    db = fresh_db(tmp_path / "m.db")
    index_mod.reindex(db)
    yield db
    db.close()


def test_the_unfloored_search_hands_over_claims_matching_only_week_or_drive(conn):
    assert len(index_mod.search_claims(conn, WEATHER, limit=8)) == 8


def test_a_question_matching_only_common_words_is_no_hit(conn):
    assert retrieval.search(conn, WEATHER, limit=8) == []


def test_one_rare_term_or_two_terms_is_a_hit_and_names_what_it_matched(conn):
    [lisbon] = retrieval.search(conn, "When does the flight to Lisbon depart?")
    assert "Lisbon" in lisbon.text and "Lisbon" in lisbon.terms
    two = retrieval.search(conn, "Which week is the plumber coming next?")
    assert any({"week", "next"} <= set(h.terms) for h in two)


def test_a_one_term_question_is_not_asked_for_two_terms(conn):
    assert retrieval.search(conn, "week?") != []


def test_the_threshold_is_the_routing_overlay_not_a_constant(conn, monkeypatch):
    assert caps_mod.DEFAULTS["floor_rare_pct"] == 5
    monkeypatch.setattr(caps_mod, "caps", lambda: {**caps_mod.DEFAULTS, "floor_rare_pct": 100})
    assert len(retrieval.search(conn, WEATHER, limit=8)) == 8


def test_no_hit_leaves_the_head_alone_in_the_block(conn):
    block, used = retrieval.memory_block(conn, WEATHER)
    # The fixture's person file puts the registry (`INDEX.md`) beside `MEMORY.md` in the head.
    assert [(u["path"], u["reason"]) for u in used] == [("INDEX.md", "head"), ("MEMORY.md", "head")]
    assert "plumber" not in block and "citation" not in block


def test_a_handed_hit_records_its_terms_for_the_inspector(conn):
    _block, used = retrieval.memory_block(conn, "When does the flight to Lisbon depart?")
    [hit] = [u for u in used if u["reason"] == "hit"]
    assert "Lisbon" in hit["terms"]


def test_a_bare_question_mark_inherits_the_previous_question(conn):
    sessions_store.create(conn, session_id="s1")
    for seq, text in enumerate(["When does the flight to Lisbon depart?", "?"], 1):
        conn.execute("INSERT INTO messages (session_id, seq, role, content, created_ms) "
                     "VALUES ('s1', ?, 'user', ?, 1)", (seq, text))
    assert loop_memory.inherited_query(conn, "s1", "?") == "When does the flight to Lisbon depart?"
    assert loop_memory.inherited_query(conn, "s1", "and Dana's car?") == "and Dana's car?"
    assert loop_memory.inherited_query(conn, "none", "?") == "?"
    assert loop_memory.inherited_query(conn, None, "?") == "?"


@pytest.mark.parametrize("question", [
    "Week ahead: what is the weather this week?",
    "Weather this week and the weeks after?",
    "Should I drive, or is driving too far in the rain?",
])
def test_one_common_word_repeated_in_another_case_or_inflection_is_still_one_word(conn, question):
    # 'after' is a second, different word: a hit may stand on it, never on the repeated one alone
    for hit in retrieval.search(conn, question, limit=8):
        assert {"after"} & set(hit.terms), hit.terms


GENERIC = Path(__file__).resolve().parents[1] / "fixtures" / "recall-generic"
GENERIC_PROMPT = "Create a task to water plants"


@pytest.fixture
def generic_conn(tmp_path, monkeypatch):
    """A folder where the prompt's generic words are common."""
    memory = tmp_path / "memory"
    shutil.copytree(GENERIC, memory)
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(memory))
    db = fresh_db(tmp_path / "m.db")
    index_mod.reindex(db)
    yield db
    db.close()


def test_an_imperative_prompt_sharing_only_generic_words_attaches_no_personal_claim(generic_conn):
    assert retrieval.search(generic_conn, GENERIC_PROMPT, limit=8) == []
    _block, used = retrieval.memory_block(generic_conn, GENERIC_PROMPT)
    assert [u for u in used if u["reason"] == "hit"] == []
