"""`pins` and `output_filter` are in the schema and the dataclass alike, and each refusal fails both."""

from __future__ import annotations

import copy

import pytest

from core.plugins.domain import workload_spec as ws
from tests.contract.schema_oracle import check, load
from tests.contract.test_workload_spec_schema import BUNDLED_MCP, edited

SCHEMA = "workload-spec.schema.json"
SHA = "ab" * 32
PINNED = edited(BUNDLED_MCP, pins={"closure": SHA, "manifest": SHA, "tools": [{"name": "Get_Time", "sha256": SHA}]},
                output_filter=False)


def test_a_pinned_spec_validates_and_round_trips():
    assert check(PINNED, SCHEMA) == []
    assert ws.WorkloadSpec.from_dict(PINNED).to_dict() == PINNED


def test_a_spec_without_either_field_still_round_trips_as_written():
    assert ws.WorkloadSpec.from_dict(BUNDLED_MCP).to_dict() == BUNDLED_MCP
    assert ws.WorkloadSpec.from_dict(BUNDLED_MCP).output_filter is True


def _pins(**fields):
    pins = copy.deepcopy(PINNED["pins"])
    pins.update(fields)
    return edited(PINNED, pins=pins)


REFUSALS = {
    "a closure that is not a hash": _pins(closure="latest"),
    "a pin without its hash": _pins(tools=[{"name": "get_time"}]),
    "a pin with an extra field": _pins(tools=[{"name": "get_time", "sha256": SHA, "note": "x"}]),
    "a pin for a name that is not a tool name": _pins(tools=[{"name": "-rm", "sha256": SHA}]),
    "pins without the closure": edited(PINNED, pins={"manifest": SHA, "tools": []}),
    "pins without the manifest": edited(PINNED, pins={"closure": SHA, "tools": []}),
    "a manifest that is not a hash": _pins(manifest="latest"),
    "an output filter that is not a boolean": edited(PINNED, output_filter="off"),
}


@pytest.mark.parametrize("why", REFUSALS)
def test_a_refusal_fails_the_schema_and_the_dataclass(why):
    assert check(REFUSALS[why], SCHEMA), why
    with pytest.raises(ValueError):
        ws.WorkloadSpec.from_dict(REFUSALS[why])


def test_a_tool_pinned_twice_is_refused_by_the_dataclass():
    twice = _pins(tools=[{"name": "t", "sha256": SHA}, {"name": "t", "sha256": SHA}])
    with pytest.raises(ValueError, match="pinned twice"):
        ws.WorkloadSpec.from_dict(twice)


def test_the_pin_name_pattern_is_the_schemas():
    assert f"^{ws.TOOL_PIN}$" == load(SCHEMA)["$defs"]["toolPin"]["properties"]["name"]["pattern"]
