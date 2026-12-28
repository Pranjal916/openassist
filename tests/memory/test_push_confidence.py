"""The push says when nothing matched (T3): `rank.NO_MATCH` and no claim, rather than nothing at all; a matched claim is pushed as before."""

from __future__ import annotations

import pytest

from core.memory.adapters import index
from core.memory.app import rank, retrieval
from tests.doubles import fresh_db, write_note

DAY = "2026-09-23"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note(f"memory/{DAY}.md", f"# {DAY}\n- Dr Wen is the family dentist — [own] you, chat, {DAY}\n- Mara plays the cello — [own] you, chat, {DAY}\n")
    index.reindex(conn)
    yield conn
    conn.close()


def test_a_question_nothing_matches_is_pushed_no_match_and_no_claim(mem):
    _framing, found, used, _hinted = retrieval.memory_parts(mem, "What is the zebra's quartz number?", limit=8)
    assert found == rank.NO_MATCH and not [u for u in used if u["reason"] == "hit"]


def test_a_question_memory_answers_is_pushed_its_claim(mem):
    _framing, found, _used, _hinted = retrieval.memory_parts(mem, "Which dentist does the family see?", limit=8)
    assert "Dr Wen" in found and rank.NO_MATCH not in found


def test_a_turn_with_no_question_is_pushed_nothing(mem):
    _framing, found, _used, _hinted = retrieval.memory_parts(mem, "", limit=8)
    assert found == ""
