"""The channel registry (`core/channels/registry.py`): a platform is one row, its adapter and its harness."""

from __future__ import annotations

import dataclasses
import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml

from core.channels.registry import CHANNELS, DISCORD, ChannelRow, available
from tests.channels.test_contract import harnesses
from tests.deploy.test_smokescreen import channels_acl_gaps

REPO = Path(__file__).resolve().parents[2]

FAKE = dataclasses.replace(DISCORD, platform="slack", title="Slack", adapter="core.channels.adapters.slack:make", hosts=("slack.com",),
                           globs=("*.slack-edge.com",), vendor="slack-sdk", harness="", manual="docs/manual/slack.md")


def vendor_gaps(rows: tuple[ChannelRow, ...]) -> list[str]:
    """Each row's `vendor` must be an adopted id in `config/vendors.json` whose package is a `pyproject.toml` dependency."""
    vendors = {v["id"]: v for v in json.loads((REPO / "config" / "vendors.json").read_text(encoding="utf-8"))["vendors"]}
    deps = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    named = {_norm(re.match(r"[A-Za-z0-9._-]+", d).group(0)) for d in deps}             # type: ignore[union-attr]
    gaps = []
    for row in rows:
        vendor = vendors.get(row.vendor)
        if vendor is None or vendor.get("verdict") != "adopted":
            gaps.append(f"config/vendors.json: add an adopted row with id {row.vendor!r} for the {row.platform!r} channel (licence, why, trigger)")
        elif _norm(vendor["name"]) not in named:
            gaps.append(f"pyproject.toml: add {vendor['name']!r} to [project].dependencies for the {row.platform!r} channel")
    return gaps


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _allowed() -> list[str]:
    return yaml.safe_load((REPO / "config" / "smokescreen" / "channels.acl.yaml").read_text(encoding="utf-8"))["default"]["allowed_domains"]


def test_every_shipped_row_has_its_vendor_and_dependency():
    assert vendor_gaps(CHANNELS) == []


def test_a_new_row_without_its_egress_lines_is_named_by_the_acl_test():
    gaps = channels_acl_gaps((*CHANNELS, FAKE), _allowed())
    assert "config/smokescreen/channels.acl.yaml: add `- 'slack.com'` under allowed_domains for the 'slack' channel row" in gaps
    assert any(g.startswith("tests/deploy/test_smokescreen.py: the glob '*.slack-edge.com'") and "GLOBS" in g for g in gaps), gaps


def test_a_new_row_without_a_harness_is_named_by_the_contract_suite():
    with pytest.raises(LookupError, match=r"the 'slack' channel row has no harness: add harness=\"tests\.channels\.slack_harness:SlackHarness\""):
        harnesses((*CHANNELS, FAKE))
    with pytest.raises(LookupError, match=r"'slack' channel row's harness 'tests\.channels\.slack_harness:SlackHarness' does not import"):
        harnesses((dataclasses.replace(FAKE, harness="tests.channels.slack_harness:SlackHarness"),))


def test_a_new_row_without_its_vendor_is_named_by_the_vendor_test():
    assert vendor_gaps((*CHANNELS, FAKE)) == [
        "config/vendors.json: add an adopted row with id 'slack-sdk' for the 'slack' channel (licence, why, trigger)"]
    declined = dataclasses.replace(FAKE, vendor="smokescreen")              # adopted, but a Go binary: no Python dependency carries it
    (gap,) = vendor_gaps((declined,))
    assert gap.startswith("pyproject.toml: add ") and gap.endswith(" to [project].dependencies for the 'slack' channel"), gap


@pytest.mark.parametrize("row", CHANNELS, ids=lambda r: r.platform)
def test_a_row_asks_for_its_token_alone_and_pairing_names_the_owner(row: ChannelRow):
    assert [(f.key, f.secret) for f in row.fields] == [("token", True)], "an id typed by hand is what pairing replaces"
    assert re.compile(row.ids) and "{application_id}" in row.invite or not row.invite


def test_discords_invite_asks_for_the_six_permissions_the_bot_uses_and_no_more():
    bits = (10, 11, 15, 16, 35, 38)   # view channels, send, attach files, read history, create public threads, send in threads
    assert DISCORD.invite.format(application_id="8000") == (
        f"https://discord.com/oauth2/authorize?client_id=8000&scope=bot&permissions={sum(1 << b for b in bits)}")


@pytest.mark.parametrize("row", CHANNELS, ids=lambda r: r.platform)
def test_a_rows_platform_manual_and_adapter_are_real(row: ChannelRow):
    assert re.fullmatch(r"[a-z0-9]{1,32}", row.platform), "the console's route takes an ascii alphanumeric platform"
    assert (REPO / row.manual).is_file()
    module, _, name = row.adapter.partition(":")
    assert (REPO / (module.replace(".", "/") + ".py")).is_file() and name


def test_the_service_runs_every_row_and_nothing_else():
    from core.channels.service import ADAPTERS

    assert sorted(ADAPTERS) == sorted(r.platform for r in CHANNELS)


def test_what_settings_draws_names_each_field_and_never_carries_a_value():
    drawn = available(DISCORD)
    assert set(drawn) == {"platform", "title", "card", "manual", "fields", "invite", "pair_link"}
    assert {tuple(sorted(f)) for f in drawn["fields"]} == {("hint", "key", "label", "placeholder", "secret")}
    assert not any("value" in f for f in drawn["fields"])
