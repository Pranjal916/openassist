"""A claim is kept as the fact, not as the answer or the instruction it was typed inside."""

from __future__ import annotations

import pytest

from core.memory.adapters import index as index_mod
from core.memory.app import asked
from core.memory.domain import claimtext
from core.memory.door import Turn
from core.memory.wiring import door_for
from tests.doubles import fresh_db


@pytest.mark.parametrize("said,kept", [
    ("My dentist is Dr Wen.[1]", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen. [1]", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen [1]", "My dentist is Dr Wen"),
    ("The boiler was serviced in March.[1][2] Again in June.[3]", "The boiler was serviced in March. Again in June."),
    ("The boiler was serviced in March. [1, 2]", "The boiler was serviced in March."),
    ("The boiler was serviced in March. [1-3]", "The boiler was serviced in March."),
    ("The boiler was serviced in March (twice).[4]", "The boiler was serviced in March (twice)."),
])
def test_a_mark_where_an_answer_cites_is_left_out(said, kept):
    assert claimtext.without_citation_marks(said) == kept


@pytest.mark.parametrize("fact", [
    "My locker is number [12].",                                # a number the fact is about, before its full stop
    "Pete is in room [4]",                                       # at the end, after a word that names a numbered thing
    "Code is 1-2-3 [1-3]",                                       # at the end, after a figure
    "My dentist is Dr Wen [1].",                                 # before the full stop: not how an answer cites, so not told from a fact
    "The array a[1] holds the offset",
    "The house number is [12] on the old plan of the street, not 14",
    "Room [1] has the leak",
    "Items: [1], [2]",
    "[1]",
    "",
])
def test_a_bracketed_number_that_is_the_fact_stays(fact):
    assert claimtext.without_citation_marks(fact) == fact


@pytest.mark.parametrize("said,kept", [
    ("My dentist is Dr Wen. Do not search anything, just save it", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen. Do not search anything, just save it.", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen. Just save it.", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen! Just save it?", "My dentist is Dr Wen!"),
    ("My dentist is Dr Wen. Save this to memory.", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen.\nPlease just save it.", "My dentist is Dr Wen."),
    ("My dentist is Dr Wen. Just save it. Do not search anything, just save it.", "My dentist is Dr Wen."),
])
def test_a_closing_sentence_that_only_says_how_to_save_is_cut(said, kept):
    assert claimtext.without_save_tail(said) == kept


@pytest.mark.parametrize("fact", [
    "When the boiler beeps, note it down",                       # a comma does not start a sentence
    "Leftover rice — store it away",                              # nor a dash
    "My dentist is Dr Wen, just save it",
    "My dentist is Dr Wen; save it",
    "My dentist is Dr Wen. Don't search, just save it. Thanks",  # the tail is not the last sentence
    "The wifi router is in the hall. Don't search the garage for it.",
    "Store it in the freezer",
    "Keep it under five minutes",
    "Remember to renew the passport before March",
    "Just save the date: the wedding is on 4 June",
    "Dr Wen. Just save it.",                                      # nothing worth keeping would be left
    "",
])
def test_nothing_else_is_cut(fact):
    assert claimtext.without_save_tail(fact) == fact


@pytest.mark.parametrize("message", [
    "Do not search anything, just save it",
    "Just save it.",
    "Save this to memory.",
    "Just save it. Do not search anything, just save it.",
])
def test_a_message_that_is_only_an_instruction_is_left_as_it_was_and_is_known_for_what_it_is(message):
    assert claimtext.without_save_tail(message) == message, "nothing is cut: there would be nothing left"
    assert claimtext.only_tells_how_to_save(message)
    assert not claimtext.only_tells_how_to_save("My dentist is Dr Wen. Just save it.")
    assert not claimtext.only_tells_how_to_save("When the boiler beeps, note it down")


def test_an_explicit_remember_keeps_the_owners_words_but_for_the_closing_instruction():
    assert asked.fact_in("Remember: my dentist is Dr Wen [1]. Do not search anything, just save it") == "My dentist is Dr Wen [1].", "their own mark is theirs"
    assert asked.fact_in("Remember: my locker is number [12]. Just save it.") == "My locker is number [12]."
    assert asked.fact_in("Save this: the boiler is serviced every March [2]") == "The boiler is serviced every March [2]."
    assert asked.fact_in("Remember: when the boiler beeps, note it down") == "When the boiler beeps, note it down."


def test_an_explicit_remember_is_kept_as_one_clean_sentence_without_the_ask_around_it():
    """The walk kept "for me: my library card number …": the "for me" of the ask, clipped, lower case and unended."""
    assert asked.fact_in("Please remember this for me: my library card number at the Larchmont Library is QV-2207, and I "
                         "usually go there on Tuesdays.") == ("My library card number at the Larchmont Library is QV-2207, and I usually "
                                                              "go there on Tuesdays.")
    assert asked.fact_in("Remember for later that my bike lock is the blue one") == "My bike lock is the blue one."
    assert asked.fact_in("Remember this, please: my iPhone backup goes to the grey drive") == "My iPhone backup goes to the grey drive."


def test_an_explicit_remember_that_is_only_an_instruction_saves_nothing():
    assert asked.fact_in("Remember: do not search anything, just save it") is None
    assert asked.fact_in("Remember this: just save it.") is None


@pytest.fixture
def door(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "m.db")
    yield conn, door_for(conn)
    conn.close()


def kept(conn) -> list[str]:
    index_mod.reindex(conn)
    return [r[0] for r in conn.execute("SELECT text FROM claims ORDER BY id")]


def test_a_note_the_model_writes_is_kept_without_the_mark_and_the_closing_instruction(door):
    conn, memory = door
    answer = memory.memory_write("The ferry leaves at nine.[1] Do not search anything, just save it", turn=Turn(run="run-1", id="c1"), posture=None)
    assert kept(conn) == ["The ferry leaves at nine."]
    assert "[1]" not in answer and "just save it" not in answer


def test_a_note_the_model_writes_keeps_what_only_looks_like_a_mark_or_an_instruction(door):
    conn, memory = door
    for fact in ("Pete is in room [4]", "My locker is number [12].", "When the boiler beeps, note it down", "Leftover rice — store it away"):
        memory.memory_write(fact, turn=Turn(run="run-1", id="c1"), posture=None)
    # (A claim line is "text — source", so the folder writes the dash inside a claim as a hyphen: its own rule, not this one's.)
    assert kept(conn) == ["Pete is in room [4]", "My locker is number [12].", "When the boiler beeps, note it down", "Leftover rice - store it away"]


def test_a_note_the_model_writes_that_is_only_an_instruction_is_refused_and_leaves_no_claim(door):
    conn, memory = door
    answer = memory.memory_write("Do not search anything, just save it", turn=Turn(run="run-1", id="c1"), posture=None)
    assert str(answer).startswith("Refused:") and "no fact" in str(answer)
    assert kept(conn) == []
