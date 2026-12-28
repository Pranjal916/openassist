"""The Python half of the input-fingerprint lockstep — see the fixture's own `why`."""

import json
from pathlib import Path

import pytest

from core.util.fingerprint import (
    UnfingerprintableInput, canonical_json, input_sha256,
)

FIXTURE = (Path(__file__).resolve().parents[2] / "gateway" / "testdata"
           / "input-fingerprint.json")


def _cases():
    parsed = json.loads(FIXTURE.read_text())
    assert len(parsed["cases"]) >= 6, "a quietly emptied fixture passes both suites forever"
    return parsed["cases"]


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c["name"])
def test_the_shared_fixture_agrees_with_this_encoder(case):
    assert input_sha256(case["tool"], case["input"], case["ns"], case["cwd"]) == case["want"]


def test_the_same_arguments_in_another_place_fingerprint_differently():
    """The whole reason the context is in the hash."""
    args = {"command": "rm -rf build"}
    shown = input_sha256("Bash", args, "work", "/data/scratch/run-1")
    elsewhere = input_sha256("Bash", args, "work", "/data/brains/work")
    other_brain = input_sha256("Bash", args, "personal", "/data/scratch/run-1")
    assert shown != elsewhere
    assert shown != other_brain
    assert elsewhere != other_brain


def test_empty_input_has_a_fingerprint_of_its_own_on_both_sides():
    # A call with no arguments is "this tool, nothing, here": it used to hash to "" ("none"), and a call
    # with none could not be held for a tap or bound to one. `gateway/testdata/input-fingerprint.json` pins the hash.
    bare = input_sha256("Bash", {}, "work", "/tmp")
    assert bare and input_sha256("Bash", None, "work", "/tmp") == bare
    assert bare != input_sha256("Write", {}, "work", "/tmp")
    assert bare != input_sha256("Bash", {}, "home", "/tmp")
    assert bare != input_sha256("Bash", {"a": 1}, "work", "/tmp")


def test_the_tool_name_is_inside_the_hash():
    args = {"command": "echo hi"}
    assert (input_sha256("Bash", args, "work", "/tmp")
            != input_sha256("Write", args, "work", "/tmp"))


def test_go_style_escapes_are_applied_after_encoding():
    assert canonical_json({"c": "a<b&c>d"}) == '{"c":"a\\u003cb\\u0026c\\u003ed"}'
    assert canonical_json({"s": "x y z"}) == '{"s":"x\\u2028y\\u2029z"}'


@pytest.mark.parametrize("bad", [
    {"n": 2**53},                    # rounds inside Go's float64 decode
    {"n": 1e16},                     # exponent-notation zones differ between encoders
    {"n": 1e-5},
    {"n": float("nan")},
    {"deep": {"list": [{"n": -(2**60)}]}},   # the walk reaches nested values
    {"x": -0.0},                     # Go keeps the sign ({"x":-0}); Python's int() drops it
], ids=["big-int", "big-float", "tiny-float", "nan", "nested-big-int", "negative-zero"])
def test_a_value_the_encoders_could_disagree_on_is_refused_not_approximated(bad):
    with pytest.raises(UnfingerprintableInput):
        canonical_json(bad)


def test_positive_zero_still_prints_as_go_prints_it():
    assert canonical_json({"x": 0.0}) == '{"x":0}'
    assert canonical_json({"x": 0}) == '{"x":0}'


def test_the_refusal_names_the_path_to_the_value():
    with pytest.raises(UnfingerprintableInput, match=r"input\.deep\.list\[0\]\.n"):
        canonical_json({"deep": {"list": [{"n": 2**60}]}})
