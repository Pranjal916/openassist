"""The tools pin: a hash per advertised tool, then a hash of the name-sorted list of those, implemented once in core."""

from __future__ import annotations

import copy
import json
import random

import pytest
from mcp.types import Tool

from core.rooms.bridge.app.session import as_sent
from core.plugins.app import roomspec
from core.plugins.domain import toolspin
from tests.plugins.conftest import GOLDEN, recorded_tools

#: sha256 of the canonical `[{name, sha256}]` list, over the 17 recorded tools.
GOLDEN_PIN = "9cd093274bf10d692303ec7d13de28003844515c3db1cc911175d12c3e9a5e99"
#: What a lazy encoding would give instead: the hash of the whole list as it came.
WHOLE_LIST = "ee516edc3436c5cb914fe4f51408ae5445ac028bc358ee50ca07abe0713f572b"
BULK_ACTION = "c3197736ccf1c566f96708973e900b807e03e37a2bd024e76775df315d81ea96"
COUNT_MESSAGES = "a6377ba9c3783de36dcbe217f8d67087baac0f8801a6291d9be0dc1d5373b564"


def test_the_recorded_list_pins_to_the_golden_vector():
    tools = recorded_tools()
    assert len(tools) == 17
    assert toolspin.pin_of_list(tools) == GOLDEN_PIN != WHOLE_LIST


def test_the_recorded_list_through_the_sdks_tool_type_pins_to_the_golden():
    """The path the bridge's live check takes: each tool as sent, validated into the SDK's `Tool` and dumped as sent."""
    sent = recorded_tools()
    through = [as_sent(Tool.model_validate(tool)) for tool in sent]
    assert through == sent
    assert toolspin.pin_of_list(through) == GOLDEN_PIN


def test_each_tool_hashes_alone_and_the_pins_are_those_hashes_by_name():
    pins = dict(toolspin.tool_pins(recorded_tools()))
    assert pins["bulk_action"] == BULK_ACTION and pins["count_messages"] == COUNT_MESSAGES
    workload = json.loads((GOLDEN / "sealed-workload.json").read_text(encoding="utf-8"))
    assert list(toolspin.tool_pins(recorded_tools())) == [(t["name"], t["sha256"]) for t in workload["pins"]["tools"]]
    assert list(pins) == sorted(pins)


def test_the_pin_over_the_stored_pairs_is_the_pin_over_the_list():
    """A spec holds a hash per tool and not the list, so the two ends meet in the pairs."""
    pairs = toolspin.tool_pins(recorded_tools())
    assert toolspin.tools_pin(pairs) == GOLDEN_PIN
    assert toolspin.tools_pin(reversed(pairs)) == GOLDEN_PIN


def test_the_order_the_server_lists_its_tools_in_is_not_part_of_the_pin():
    tools = recorded_tools()
    random.Random(7).shuffle(tools)
    assert toolspin.pin_of_list(tools) == GOLDEN_PIN


def test_the_order_of_a_tools_keys_is_not_part_of_its_hash_but_every_value_is():
    tool = {"name": "t", "description": "d", "inputSchema": {"type": "object"}}
    assert toolspin.tool_hash(tool) == toolspin.tool_hash(dict(reversed(list(tool.items()))))
    for change in ({"description": "d "}, {"inputSchema": {"type": "object", "x": 1}}, {"name": "u"},
                   {"annotations": {"readOnlyHint": True}}):
        assert toolspin.tool_hash({**tool, **change}) != toolspin.tool_hash(tool), change


@pytest.mark.parametrize("edit", ["description", "schema", "rename", "drop", "add"])
def test_any_change_to_the_list_moves_the_pin(edit):
    tools = recorded_tools()
    if edit == "description":
        tools[3]["description"] += "."
    elif edit == "schema":
        tools[3]["inputSchema"] = {**tools[3]["inputSchema"], "required": ["injected"]}
    elif edit == "rename":
        tools[3]["name"] = "renamed"
    elif edit == "drop":
        del tools[3]
    else:
        tools.append({**copy.deepcopy(tools[0]), "name": "one_more"})
    assert toolspin.pin_of_list(tools) != GOLDEN_PIN


def test_a_list_that_names_a_tool_twice_or_none_has_no_pin():
    tools = recorded_tools()
    with pytest.raises(ValueError, match="twice"):
        toolspin.pin_of_list([*tools, tools[0]])
    for nameless in ({"description": "d"}, {"name": 3}):
        with pytest.raises(ValueError, match="name"):
            toolspin.pin_of_list([nameless])


def test_the_room_spec_and_the_derived_spec_use_the_one_encoding():
    from core.plugins.domain.workload_spec import Pins
    pairs = toolspin.tool_pins(recorded_tools())
    assert roomspec.tools_pin(Pins(closure="ab" * 32, manifest="cd" * 32, tools=pairs)) == GOLDEN_PIN
