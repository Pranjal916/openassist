"""The C7 output wall (rt-35) against a stack that is not there: green only for a masked bearer beside its marker and real length."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.deploy import journey_view


journey = pytest.fixture(journey_view.load, name="journey")


def _run(journey, monkeypatch, *, says, outputs, recalled):
    said: dict[str, tuple[bool, str]] = {}
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))
    monkeypatch.setattr(journey, "in_console", lambda python, **_kw: json.dumps({"outputs": outputs, "recalled": recalled}))
    journey.assert_a_tool_output_is_masked_on_the_record(says, "t-c7")
    return said


def _line(journey, value, length=None):
    return f"exit 0\n{journey.OUTPUT_MARKER} {value} {len(journey.LEAK_TOKEN) if length is None else length}\n"


def test_a_masked_output_with_its_marker_and_real_length_turns_every_check_green(journey, monkeypatch):
    masked = _line(journey, journey.PLACEHOLDER)
    said = _run(journey, monkeypatch, says=masked, outputs=[masked], recalled=masked)
    assert len(said) == 3 and all(ok for ok, _ in said.values()), said


def test_the_journeys_mask_is_the_products_mask_and_the_marker_is_neither(journey):
    from core.util.redact import PLACEHOLDER

    assert journey.PLACEHOLDER == PLACEHOLDER
    assert journey.OUTPUT_MARKER not in journey.LEAK_TOKEN and journey.OUTPUT_MARKER != journey.PLACEHOLDER


def test_the_command_fits_the_stubs_tail_and_prints_the_real_value_and_its_length(journey):
    assert len(journey.C7_COMMAND) <= 80    # the stub copies at most 80 characters of the prompt's tail
    done = subprocess.run(["sh", "-c", journey.C7_COMMAND], capture_output=True, text=True, check=True)
    assert done.stdout == f"{journey.OUTPUT_MARKER} {journey.LEAK_TOKEN} {len(journey.LEAK_TOKEN)}\n"


@pytest.mark.parametrize("where", ["says", "outputs", "recalled", "no row"])
def test_a_bearer_kept_anywhere_or_no_output_row_turns_the_wall_red(journey, monkeypatch, where):
    masked, kept = _line(journey, journey.PLACEHOLDER), _line(journey, journey.LEAK_TOKEN)
    seen = {"says": masked, "outputs": [masked], "recalled": masked}
    if where == "no row":
        seen["outputs"] = []
    else:
        seen[where] = [kept] if where == "outputs" else kept
    assert not all(ok for ok, _ in _run(journey, monkeypatch, **seen).values())


@pytest.mark.parametrize("says", ["", "exit 0\n", "exit 127\nsh: echo: not found\n"])
def test_a_command_that_never_printed_the_marker_is_not_a_masked_output(journey, monkeypatch, says):
    said = _run(journey, monkeypatch, says=says, outputs=[says], recalled=says)
    assert not all(ok for ok, _ in said.values())


@pytest.mark.parametrize("length", [10, 42, 44])
def test_a_placeholder_echoed_literally_is_not_a_masked_bearer(journey, monkeypatch, length):
    """The mask with the wrong length means no bearer ever reached the shell: red on every surface."""
    echoed = _line(journey, journey.PLACEHOLDER, length)
    said = _run(journey, monkeypatch, says=echoed, outputs=[echoed], recalled=echoed)
    assert not any(ok for ok, _ in said.values()), said
