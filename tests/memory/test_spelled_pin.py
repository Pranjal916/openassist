"""A PIN spelled out in words is secret-shaped."""

from __future__ import annotations

import json

import pytest

from core.memory.app import curate as curate_mod
from core.memory.adapters import folder, store
from tests.doubles import scripted_asker
from tests.memory.test_curate import DAY, Scripted, _day_with, mem  # noqa: F401

#: Every cardinal English number word `_COMMON_WORDS` must not hold. "first" and the other
#: ordinals are not here: they do not spell a PIN.
NUMBER_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy "
    "eighty ninety hundred thousand").split()


def test_the_common_word_list_holds_no_number_word():
    assert sorted(set(NUMBER_WORDS) & curate_mod._COMMON_WORDS) == []


def test_a_number_word_straight_after_a_label_is_a_value_not_prose():
    """The list's consequence, one word at a time: the frame is the existing prose control."""
    assert not curate_mod.is_sensitive("the pin is in the drawer")
    still_prose = [w for w in NUMBER_WORDS
                   if not curate_mod.is_sensitive(f"the pin is {w} in the drawer")]
    assert still_prose == []


@pytest.mark.parametrize("text", [
    "my pin is four four seven one",
    "the code is one two three four",
    "the code is four-four-seven-one",
    "the pin is four four seven",
    "the pin is twenty five",
])
def test_a_spelled_out_pin_is_secret_shaped(text):
    """The first two are the shapes a PIN is read aloud in, the code one with no label word."""
    assert curate_mod.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "the code is reviewed by four teams, one reviewer and two bots",
    "four of us shipped one fix in two days",
    "the code is in the repo",
])
def test_ordinary_prose_naming_numbers_is_not_a_pin(text):
    assert not curate_mod.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "the gate code is 4471",
    "the alarm code is 4471",
    "the door code: 8820",
    "alarm code = 4471",
    "code is 4471",
])
def test_a_door_or_gate_code_in_digits_is_secret_shaped(text):
    """`code` is no label word (on purpose: "status code 200")."""
    assert curate_mod.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "the lock combination is four oh seven one",
    "the combination is four-oh-seven-one",
])
def test_an_oh_inside_a_spelled_run_counts_as_zero(text):
    assert curate_mod.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "status code 200",
    "error code 4471",
    "the exit code is 0",
    "http code 200",
    "the area code is 206",
    "the gate code is 447",
    "oh one two three",
])
def test_category_codes_short_codes_and_a_leading_oh_stay_accepted(text):
    """status, error, exit and http name a category, not a secret; fewer than four digits is no code."""
    assert not curate_mod.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "the zip code is 98101",
    "promo code is 2026",
    "the area code is 20655",
])
def test_zip_promo_and_area_codes_are_not_door_codes(text):
    """The digit-code rule fires only on the secret nouns (door, gate, alarm, lock, safe) or a bare "code"."""
    assert not curate_mod.is_sensitive(text), text


@pytest.mark.parametrize(("claim", "promoted"), [
    ("my pin is four four seven one", False),
    ("the code is one two three four", False),
    ("the gate code is 4471", False),
    ("the lock combination is four oh seven one", False),
    ("the code is reviewed by four teams, one reviewer and two bots", True),
])
def test_curation_writes_no_claim_for_a_spelled_out_pin(mem, claim, promoted):  # noqa: F811
    """The model promotes each claim with its own words as the quote; only the secret shape decides."""
    _day_with(mem, claim)
    model = Scripted({"promote": [{"from": "D1", "claim": claim, "quote": claim}]})
    done = curate_mod.curate(mem, trace_id="c1", day=DAY, asker=scripted_asker(model))
    if promoted:
        assert done.promoted == [claim]
        return
    assert not done.promoted
    assert not store.resolve(folder.MEMORY_FILE).exists()
    assert done.decisions == [{"claim": curate_mod.SENSITIVE_PLACEHOLDER,
                               "decision": "dropped-sensitive", "audit_id": ""}]
    assert claim not in json.dumps(done.decisions)


@pytest.mark.xfail(strict=True, reason=(
    "known gap: `_SECRET_LABEL` reads only the first word after the connector, so a passphrase "
    "opening with a common word is accepted. Refusing 'a common word, then two that are not' "
    "also refuses prose (see the test below); closing this needs a signal other than the words."))
@pytest.mark.parametrize("text", [
    "the passphrase is correct horse battery staple",
    "my password is wrong horse battery staple",
])
def test_a_passphrase_opening_with_a_common_word_is_a_known_gap(text):
    assert curate_mod.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "the token is the job's own",
    "the password is the dog's name",
    "the token is the one thing this program holds that must not come out.",
])
def test_the_prose_a_passphrase_rule_must_keep_accepting(text):
    """What a first-word-then-two-uncommon-words rule refused when tried."""
    assert not curate_mod.is_sensitive(text), text
