"""The computed risk profile (`docs/specs/plugins.md`)."""

from __future__ import annotations

import copy
import dataclasses
import itertools
import json
from datetime import date, timedelta

import pytest

from core.plugins.adapters import checked, riskprofile
from core.plugins.domain import block, risk
from core.plugins.domain.risk import HostClass, Inputs, Publisher
from core.plugins.domain.workload_spec import FsMode, MemoryAccess, Tier
from core.plugins.ports import StoreError
from tests.plugins import checked_entries, widgets
from tests.plugins.labfile import EXAMPLE

TODAY = date(2026, 10, 31)
PROFILE = riskprofile.load()
ROWS = ("open-hosts", "memory-write", "unmaintained", "remote-shell", "ours", "checked-reads", "checked", "other-named", "default")
OK = Inputs(Publisher.CHECKED, block=True, hosts=HostClass.NAMED, maintained=True)


def score(raw: dict, tools: list[dict], *, today: date = TODAY, profile: risk.Profile = PROFILE) -> risk.Assessment:
    return risk.assess_entry(block.parse_entry(raw), tools, profile, today)


def changed(raw: dict, **upstream) -> dict:
    out = copy.deepcopy(raw)
    out["upstream"] = {**out["upstream"], **upstream}
    return out


def test_the_shipped_rows_stand_in_the_order_the_lld_gives():
    """First match wins, so the order is the policy: the high rows come first so that an ours or a checked plugin reaches them."""
    assert tuple(row.name for row in PROFILE.rows) == ROWS


#: One input for each row, chosen so that no row before it matches: a row that never executes would be a row nobody could tune.
REACH: dict[str, tuple[Inputs, Tier]] = {
    "open-hosts": (Inputs(Publisher.CHECKED, block=True, hosts=HostClass.OPEN, maintained=True), Tier.HIGH),
    "memory-write": (Inputs(Publisher.OURS, block=True, hosts=HostClass.NONE, memory=MemoryAccess.WRITE, maintained=True), Tier.HIGH),
    "unmaintained": (Inputs(Publisher.CHECKED, block=True, hosts=HostClass.NONE, maintained=False), Tier.HIGH),
    "remote-shell": (Inputs(Publisher.OURS, block=True, hosts=HostClass.NONE, maintained=True, shell=True), Tier.HIGH),
    "ours": (Inputs(Publisher.OURS, block=True, hosts=HostClass.NAMED, send_tools=3, maintained=True), Tier.LOW),
    "checked-reads": (Inputs(Publisher.CHECKED, block=True, hosts=HostClass.NONE, maintained=True), Tier.LOW),
    "checked": (Inputs(Publisher.CHECKED, block=True, hosts=HostClass.NAMED, send_tools=1, maintained=True), Tier.MEDIUM),
    "other-named": (Inputs(Publisher.OTHER, block=True, hosts=HostClass.NAMED, send_tools=1, maintained=True), Tier.MEDIUM),
    "default": (Inputs(Publisher.OTHER, block=True, hosts=HostClass.NONE, maintained=True), Tier.MEDIUM),
}


def test_every_row_of_the_shipped_profile_executes():
    assert set(REACH) == set(ROWS), "a row without an input that reaches it is untested"
    for name, (inputs, tier) in REACH.items():
        got = risk.assess(inputs, PROFILE)
        assert (got.rule, got.tier, got.floored) == (name, tier, False), name
        assert got.reason and got.inferred == ()


def test_a_profile_that_matches_nothing_is_high_and_says_so():
    got = risk.assess(OK, risk.Profile((), 365))
    assert (got.tier, got.rule, got.floored) == (Tier.HIGH, "none", False)


#: Inputs that reach every row, each with the fields inference filled in.
INFERRED = tuple(dataclasses.replace(inputs, block=False, inferred=("hosts", "secrets")) for inputs, _ in REACH.values())


def test_an_inferred_field_floors_the_tier_at_high_under_every_permutation_of_the_rows():
    for rows in itertools.permutations(PROFILE.rows):
        profile = risk.Profile(rows, PROFILE.maintained_within_days)
        for inputs in INFERRED:
            got = risk.assess(inputs, profile)
            assert got.tier is Tier.HIGH and got.inferred == ("hosts", "secrets")


def test_a_profile_that_calls_everything_low_cannot_lower_the_floor():
    everything_low = risk.Profile((risk.Row("anything", (), Tier.LOW, "anything goes"),), 365)
    assert risk.assess(OK, everything_low).tier is Tier.LOW
    got = risk.assess(INFERRED[0], everything_low)
    assert (got.tier, got.rule, got.floored) == (Tier.HIGH, "anything", True)
    assert "hosts, secrets" in got.reason and "inferred" in got.reason


def test_a_plugin_that_declares_everything_is_not_floored():
    got = risk.assess(REACH["checked-reads"][0], PROFILE)
    assert (got.tier, got.floored, got.inferred) == (Tier.LOW, False, ())


def test_the_floor_is_not_something_a_row_or_the_file_can_say():
    body = json.loads(riskprofile.path().read_text(encoding="utf-8"))
    assert "floor" not in json.dumps(body).lower()
    for key, value in (("floor", "low"), ("inferred", ["hosts"])):
        with pytest.raises(ValueError, match="unknown"):
            risk.Profile.from_dict({**body, key: value})
    with pytest.raises(ValueError, match="unknown"):
        risk.Profile.from_dict({**body, "rows": [{**body["rows"][0], "floor": True}]})
    with pytest.raises(ValueError, match="inferred"):
        risk.Profile.from_dict({**body, "rows": [{**body["rows"][0], "when": {"inferred": ["hosts"]}}, *body["rows"][1:]]})


def test_filesystem_computes_low():
    got = score(checked_entries.filesystem(), checked_entries.filesystem_tools())
    assert (got.tier, got.rule) == (Tier.LOW, "checked-reads")


def test_what_counts_as_maintained_is_the_upstream_repositorys_and_not_the_pinned_images():
    """`mcp/filesystem` stops at 1.0.2, from 2025-09, while the repository it is built from ships all the while."""
    raw, tools = checked_entries.filesystem(), checked_entries.filesystem_tools()
    assert score(changed(raw, last_release="2025-09-20"), tools).rule == "unmaintained"
    assert score(changed(raw, last_release=TODAY.isoformat()), tools).tier is Tier.LOW


def test_a_release_is_recent_for_exactly_the_days_the_profile_states():
    raw, tools = checked_entries.filesystem(), checked_entries.filesystem_tools()
    limit = PROFILE.maintained_within_days
    assert limit == 365
    assert score(changed(raw, last_release=(TODAY - timedelta(days=limit)).isoformat()), tools).tier is Tier.LOW
    assert score(changed(raw, last_release=(TODAY - timedelta(days=limit + 1)).isoformat()), tools).rule == "unmaintained"
    assert score(changed(raw, last_release=(TODAY + timedelta(days=3)).isoformat()), tools).tier is Tier.LOW, "a clock behind the list is not age"


def test_an_entry_that_records_nothing_of_its_upstream_is_unmaintained_and_one_that_is_archived_is_too():
    raw, tools = checked_entries.filesystem(), checked_entries.filesystem_tools()
    assert score({k: v for k, v in raw.items() if k != "upstream"}, tools).rule == "unmaintained"
    assert score(changed(raw, archived=True), tools).rule == "unmaintained"


def test_our_own_plugin_with_no_upstream_to_read_is_not_unmaintained():
    ours = risk.inputs_of(block.parse_entry(checked_entries.filesystem()).block.servers[0], [], publisher=Publisher.OURS, upstream=None,
                          today=TODAY, within_days=365)
    assert ours.maintained and risk.assess(ours, PROFILE).rule == "ours"


def test_a_checked_plugin_with_open_hosts_computes_high():
    raw, tools = widgets.entry_dict(), widgets.TOOLS
    raw["upstream"] = {"repository": "example/widgets", "last_release": "2026-10-01"}
    hosts = raw["block"]["servers"]["widgets"]["hosts"]
    assert score(raw, tools).tier is Tier.MEDIUM
    hosts[:] = [f"api{n}.widgets.example" for n in range(8)]
    assert score(raw, tools).tier is not Tier.HIGH, "eight hosts are named"
    hosts.append("api8.widgets.example")
    got = score(raw, tools)
    assert (got.tier, got.rule) == (Tier.HIGH, "open-hosts")


def test_a_checked_plugin_that_asks_to_write_to_memory_computes_high():
    raw = checked_entries.filesystem()
    raw["block"]["servers"]["filesystem"]["capabilities"]["memory"] = "write"
    got = score(raw, checked_entries.filesystem_tools())
    assert (got.tier, got.rule) == (Tier.HIGH, "memory-write")
    raw["block"]["servers"]["filesystem"]["capabilities"]["memory"] = "read"
    assert score(raw, checked_entries.filesystem_tools()).tier is Tier.LOW


@pytest.mark.parametrize("name", sorted(checked_entries.ALL))
def test_the_computed_tier_of_each_plugin_the_lld_scores_is_the_one_it_names(name):
    entry, tools = checked_entries.ALL[name]
    raw = entry()
    got = score(raw, tools())
    assert got.tier.value == raw["tier"], (name, got)
    assert (got.rule, got.floored) == ({"filesystem": "checked-reads"}.get(name, "checked"), False)


def test_the_computed_tier_of_every_shipped_entry_is_its_fixed_one():
    """A listed plugin's `tier` is what the list's owner expects the rows to compute."""
    for name, listed in checked.load(lab=EXAMPLE).items():
        (server,) = listed.entry.block.servers
        assert risk.assess_entry(listed.entry, checked_entries.tools_of(*(t.name for t in server.tools)), PROFILE, TODAY).tier is listed.entry.tier, name
    assert not {"destructive_tools"} & {key for row in PROFILE.rows for key, _ in row.when}, "this wall cannot see a label offline"


def test_a_destructive_label_and_a_send_direction_are_counted_apart():
    inputs = risk.of_entry(block.parse_entry(checked_entries.google_workspace()), checked_entries.google_tools(), TODAY, 365)
    assert (inputs.send_tools, inputs.destructive_tools, inputs.scopes) == (2, 1, 2)
    fs = risk.of_entry(block.parse_entry(checked_entries.filesystem()), checked_entries.filesystem_tools(), TODAY, 365)
    assert (fs.send_tools, fs.destructive_tools, fs.hosts, fs.files, fs.signed) == (0, 0, HostClass.NONE, True, True)


def test_a_tool_the_list_makes_a_send_counts_whatever_its_label_says():
    raw = checked_entries.github()
    tools = checked_entries.tools_of("create_issue", create_issue={"readOnlyHint": True})
    assert risk.of_entry(block.parse_entry(raw), tools, TODAY, 365).send_tools == 1


@pytest.mark.parametrize("hosts, patterns, want", [
    ((), False, HostClass.NONE), (("a.example",), False, HostClass.NAMED), (tuple(f"h{n}.example" for n in range(8)), False, HostClass.NAMED),
    (tuple(f"h{n}.example" for n in range(9)), False, HostClass.OPEN), (("a.example",), True, HostClass.OPEN), ((), True, HostClass.OPEN)])
def test_hosts_are_none_named_or_open(hosts, patterns, want):
    assert risk.host_class(hosts, patterns=patterns) is want


def test_files_start_read_only_on_a_high_tier_and_at_the_plugins_own_ceiling_otherwise():
    assert risk.files_mode(Tier.HIGH) is FsMode.RO
    assert risk.files_mode(Tier.MEDIUM) is None and risk.files_mode(Tier.LOW) is None


def test_the_profile_that_ships_parses_and_states_the_age_it_counts():
    assert PROFILE.maintained_within_days == 365 and all(row.reason for row in PROFILE.rows)
    assert risk.Profile.from_dict(json.loads(riskprofile.path().read_text(encoding="utf-8"))) == PROFILE


@pytest.mark.parametrize("input_name", risk.INPUTS)
def test_every_input_can_be_what_a_row_asks_about(input_name):
    sample = {"publisher": "ours", "block": True, "hosts": "open", "memory": "write", "files": True, "scopes": {"min": 1},
              "destructive_tools": {"min": 1}, "send_tools": {"min": 1}, "maintained": True, "signed": True, "shell": True}
    row = risk.Row.from_dict({"name": "r", "when": {input_name: sample[input_name]}, "tier": "low", "reason": "r"})
    hit = Inputs(Publisher.OURS, block=True, hosts=HostClass.OPEN, memory=MemoryAccess.WRITE, files=True, scopes=2,
                 destructive_tools=1, send_tools=1, maintained=True, signed=True, shell=True)
    miss = Inputs(Publisher.OTHER, block=False, hosts=HostClass.NONE)
    assert row.matches(hit) and not row.matches(miss)


def test_a_condition_is_one_value_any_of_a_list_or_a_range_of_a_count():
    row = risk.Row.from_dict
    inputs = Inputs(Publisher.CHECKED, block=True, hosts=HostClass.NAMED, send_tools=2)
    assert row({"name": "r", "when": {"send_tools": {"min": 1, "max": 2}}, "tier": "low", "reason": "r"}).matches(inputs)
    assert not row({"name": "r", "when": {"send_tools": {"max": 1}}, "tier": "low", "reason": "r"}).matches(inputs)
    assert row({"name": "r", "when": {"hosts": ["none", "named"], "publisher": "checked"}, "tier": "low", "reason": "r"}).matches(inputs)
    assert not row({"name": "r", "when": {"hosts": ["none", "open"]}, "tier": "low", "reason": "r"}).matches(inputs)


def good() -> dict:
    return copy.deepcopy(json.loads(riskprofile.path().read_text(encoding="utf-8")))


@pytest.mark.parametrize("why, change", {
    "a key it does not name": lambda body: body.update(strict=True),
    "another version": lambda body: body.update(version=2),
    "no rows": lambda body: body.update(rows=[]),
    "no row that matches everything": lambda body: body.update(rows=body["rows"][:-1]),
    "a row after the one that matches everything": lambda body: body["rows"].append(body["rows"][0] | {"name": "later"}),
    "a row named twice": lambda body: body["rows"][1].update(name=body["rows"][0]["name"]),
    "a tier that is not one": lambda body: body["rows"][0].update(tier="critical"),
    "an input it does not have": lambda body: body["rows"][0].update(when={"colour": "red"}),
    "a word the input does not take": lambda body: body["rows"][0].update(when={"hosts": "wide"}),
    "a range on a word": lambda body: body["rows"][0].update(when={"hosts": {"min": 1}}),
    "a word for a count": lambda body: body["rows"][0].update(when={"send_tools": "many"}),
    "a boolean for a count": lambda body: body["rows"][0].update(when={"send_tools": True}),
    "an empty list": lambda body: body["rows"][0].update(when={"hosts": []}),
    "a range backwards": lambda body: body["rows"][0].update(when={"send_tools": {"min": 3, "max": 1}}),
    "no reason": lambda body: body["rows"][0].update(reason=""),
    "no age": lambda body: body.pop("maintained_within_days"),
    "an age of none": lambda body: body.update(maintained_within_days=0),
    "an age of ten thousand days": lambda body: body.update(maintained_within_days=10_000),
    "an age that is a boolean": lambda body: body.update(maintained_within_days=True),
}.items())
def test_a_profile_that_is_not_whole_is_refused(why, change):
    body = good()
    change(body)
    with pytest.raises(ValueError):
        risk.Profile.from_dict(body)


def test_a_profile_file_that_cannot_be_read_is_an_error_and_never_an_empty_profile(tmp_path):
    torn = tmp_path / "risk-profile.json"
    torn.write_text("{torn", encoding="utf-8")
    for file in (torn, tmp_path / "not-there.json"):
        with pytest.raises(StoreError):
            riskprofile.load(file)
