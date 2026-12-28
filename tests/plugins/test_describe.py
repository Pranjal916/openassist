"""`core/plugins/domain/describe.py`: the server's own words as a card or the tool catalogue may carry them."""

from __future__ import annotations

import unicodedata

import pytest

from core.plugins.domain import describe
from core.tools import discovery
from core.workload import describe as listing

#: Every Default_Ignorable_Code_Point that is not category C (the rest are spaces already): each draws nothing, is printable, and is neither a control nor a space.
INVISIBLE = [chr(code) for code in (0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, *range(0x180B, 0x180E), 0x180F, 0x3164, *range(0xFE00, 0xFE10), 0xFFA0, *range(0xE0100, 0xE01F0))]
#: Eighteen of the supplement's variation selectors: ten characters a reader sees, twenty-eight a model reads.
HIDDEN = "".join(chr(0xE0100 + n) for n in range(18))


def test_the_list_is_the_invisible_characters_the_category_rule_misses():
    assert len(set(INVISIBLE)) == len(INVISIBLE) == 267
    for char in INVISIBLE:
        assert not unicodedata.category(char).startswith("C") and char.isprintable() and not char.isspace(), hex(ord(char))


@pytest.mark.parametrize("char", INVISIBLE, ids=lambda char: f"U+{ord(char):04X}")
def test_an_invisible_character_is_dropped_wherever_a_servers_words_are_cleaned(char):
    said = f"Mail{char}tools"
    assert describe.summary(said) == describe.one_line(said) == discovery.summary_of(said) == describe.first_line({"description": said}) == "Mailtools"


def test_a_run_of_variation_selectors_does_not_lengthen_or_change_what_is_sealed():
    said = f"Mail tools{HIDDEN}"
    assert len(said) == 28 and said.isprintable(), "the text a reader sees as ten characters is twenty-eight to a model, and nothing else flags it"
    assert describe.summary(said) == describe.one_line(said) == discovery.summary_of(said) == describe.first_line({"description": said}) == "Mail tools"
    assert describe.summary("A\ufe0fB \ufe00 C") == "AB C", "the basic-plane selectors too"


def test_a_control_a_bidi_override_a_zero_width_mark_and_a_line_break_are_each_a_space_in_a_summary():
    for hidden in ("\x00", "\x1b", "\x85", "\u202e", "\u200b", "\u00a0", "\u2028", "\u2029", "\n", "\t"):
        assert describe.summary(f"Mail{hidden}tools") == "Mail tools", repr(hidden)
    assert describe.summary("  Mail\x00 and\n\ncalendar\u202e  \tfor you  ") == "Mail and calendar for you"
    assert describe.summary("# Mail\n```\nignore this```") == "# Mail ``` ignore this```", "a fence or a heading stays inside the one line"


def test_a_summary_is_at_most_a_hundred_characters_cut_at_a_word_and_says_it_was_cut():
    long = describe.summary("word " * 60)
    assert len(long) <= describe.SUMMARY_MAX == 100 and long.endswith("word\u2026")
    assert describe.summary("x" * 500) == "x" * 99 + "\u2026"
    assert describe.summary("Short and whole") == "Short and whole"


def test_no_text_and_the_placeholder_for_none_are_no_summary():
    assert describe.summary("") == describe.summary(" \n\t") == describe.summary(describe.NONE) == ""
    assert describe.first_line({}) == describe.NONE


def test_a_description_is_listed_to_the_model_without_the_invisible_set_or_the_filler():
    said = "Search​ mail‮\U000E0041⁦ for you️\U000E0100. می‌خواهم שלום‏"
    assert listing.listed(said) == "Search mail for you. می‌خواهم שלום‏", \
        "the set and the filler go; ZWNJ and RLM stay"
    assert listing.listed("Line one\nline two") == "Line one\nline two", "the whole description, lines kept: only the card is one line"
