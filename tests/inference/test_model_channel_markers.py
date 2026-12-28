"""Channel-format markers (Harmony's `<|channel|>`, `<|call|>`, `<|constrain|>`) that leak into a tool call's fields are the model's framing, not the call."""

import pytest

from core.inference.model import _parse_tool_calls


def _call(name, arguments):
    return [{"id": "c1", "function": {"name": name, "arguments": arguments}}]


@pytest.mark.parametrize("raw_name,clean", [
    ("spawn<|channel|>commentary", "spawn"),
    ("memory_search<|channel|>commentary", "memory_search"),
    ("bash<|constrain|>json", "bash"),
    ("web_search<|call|>", "web_search"),
    ("memory_read", "memory_read"),
])
def test_a_marker_after_the_tool_name_is_dropped(raw_name, clean):
    """A channel marker after a tool's name is cut, leaving the tool."""
    (got,) = _parse_tool_calls(_call(raw_name, {"query": "x"}))
    assert got.name == clean


def test_a_marker_in_the_middle_of_real_text_is_left_alone():
    """A marker-like string inside a real argument is not rewritten."""
    (got,) = _parse_tool_calls(_call("bash", {"command": "echo '<|' | grep x"}))
    assert got.arguments == {"command": "echo '<|' | grep x"}


def test_a_name_that_is_only_a_marker_is_skipped():
    assert _parse_tool_calls(_call("<|channel|>commentary", {})) == ()


@pytest.mark.parametrize("raw,clean", [
    ('{"query": "weather"}<|call|>', {"query": "weather"}),
    ('{"query": "a<|channel|>commentary"}', {"query": "a"}),
    ({"query": "weather<|call|>"}, {"query": "weather"}),
    ({"nested": {"q": ["x<|end|>"]}}, {"nested": {"q": ["x"]}}),
])
def test_a_trailing_marker_in_the_arguments_is_dropped(raw, clean):
    (got,) = _parse_tool_calls(_call("web_search", raw))
    assert got.arguments == clean
