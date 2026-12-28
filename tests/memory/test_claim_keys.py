"""A note's question, title and aliases join the claim index."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import index as index_mod
from core.memory.app import retrieval
from tests.doubles import write_note

MONEY = """---
title: Money
question: What does Dana pay the bank each month?
aliases: [mortgage, paycheck]
as_of: 2026-09-01
---
## Claims
- The payment is 2140 a month — curation, from memory/2026-09-01.md, 2026-09-01
- The rainy day pot holds six months of spending — curation, from memory/2026-09-01.md, 2026-09-01
"""
OTHER = "# 2026-09-30\n- Dana pays the gym every month — you, chat, 2026-09-30\n"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note("memory/areas/money.md", MONEY)
    write_note("memory/2026-09-30.md", OTHER)
    index_mod.reindex(conn)
    yield conn
    conn.close()


def _paths(conn, query: str) -> list[str]:
    return [f"{h.path}:{h.line_no}" for h in retrieval.search(conn, query, limit=5)]


def test_the_keys_column_holds_the_question_title_and_aliases_not_a_bare_date(mem):
    keys = {r[0]: r[1] for r in mem.execute("SELECT path, keys FROM claims")}
    assert keys["memory/areas/money.md"] == (
        "What does Dana pay the bank each month? Money mortgage paycheck")
    assert keys["memory/2026-09-30.md"] == ""


def test_a_paraphrase_that_shares_no_word_with_the_claim_finds_it_through_the_question(mem):
    assert _paths(mem, "who is my bank")[0].startswith("memory/areas/money.md")
    assert _paths(mem, "what is the mortgage")[0].startswith("memory/areas/money.md")


def test_a_key_term_is_rare_by_note_so_one_key_word_carries_a_hit(mem):
    # "paycheck" is on both claims of one note: the floor counts the note once, so it passes
    # alone (a floor over claims would see two and refuse it in a folder this small).
    assert _paths(mem, "paycheck")


def test_a_text_match_still_outranks_a_key_only_match(mem):
    got = _paths(mem, "gym month")
    assert got[0] == "memory/2026-09-30.md:2"


def test_a_claim_with_no_key_match_is_not_made_a_hit_by_another_notes_key(mem):
    assert _paths(mem, "zebra") == []

