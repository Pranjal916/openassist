"""The Persona tab's fields compile to one note and read back from it."""

from __future__ import annotations

import pytest

from core.agent.context import personaform as form


def test_the_two_fields_become_two_sections_and_read_back():
    note = form.compile_note("Plain and short.", "Sign emails Dana.\nNever before 9:00.")
    assert note == "## Tone\nPlain and short.\n\n## Standing instructions\nSign emails Dana.\nNever before 9:00.\n"
    assert form.parse_note(note) == ("Plain and short.", "Sign emails Dana.\nNever before 9:00.")


def test_a_blank_field_leaves_its_section_out_and_two_blank_fields_leave_no_note():
    assert form.compile_note("", "Be brief.") == "## Standing instructions\nBe brief.\n"
    assert form.compile_note("  \n", " ") == ""
    assert form.parse_note("") == ("", "")


def test_a_note_written_by_hand_reads_as_instructions_whole_so_a_save_loses_nothing():
    by_hand = "You are my sous-chef.\nNever suggest cilantro."
    tone, rules = form.parse_note(by_hand)
    assert (tone, rules) == ("", by_hand)
    assert form.parse_note(form.compile_note(tone, rules)) == (tone, rules)


def test_text_under_another_heading_or_before_the_first_is_kept_with_the_instructions():
    note = "Hello.\n\n## Tone\nWarm.\n\n## Reminders\nWater the plants.\n\n## Standing instructions\nShort.\n"
    tone, rules = form.parse_note(note)
    assert tone == "Warm."
    assert rules == "Hello.\n\n## Reminders\nWater the plants.\n\nShort."
    assert form.parse_note(form.compile_note(tone, rules))[1] == rules


@pytest.mark.parametrize("heading", ["## tone", "##   Tone  ", "## TONE"])
def test_the_heading_is_found_whatever_its_case_or_spacing(heading):
    assert form.parse_note(f"{heading}\nDry.\n")[0] == "Dry."


def test_the_size_is_counted_at_four_bytes_to_a_token():
    assert form.tokens("") == 0 and form.tokens("abcd") == 1 and form.tokens("abcde") == 2
