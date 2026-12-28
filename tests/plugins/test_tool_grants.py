"""A grant that lacks a scope leaves the tools that need it off."""

from __future__ import annotations

import pytest

from core.plugins.app import roomspec
from core.plugins.domain import entryspec, grants, origin
from core.plugins.domain.block import parse_entry
from core.plugins.domain.canonical import SpecError, seal
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from tests.plugins import widgets
from tests.plugins.store_room import SETTINGS

READ, SEND = "https://x.example/auth/mail.read", "https://x.example/auth/mail.send"
NEEDS = {"get_me": [READ], "create_issue": [READ, SEND]}


def spec(**change) -> WorkloadSpec:
    return seal(WorkloadSpec.from_dict({**widgets.spec_dict(), "tool_scopes": NEEDS, **change}))


def test_a_grant_leaves_out_the_tools_whose_scopes_it_lacks_and_names_what_each_lacks():
    assert grants.lacking(spec().tool_scopes, {READ}) == {"create_issue": (SEND,)}
    assert grants.lacking(spec().tool_scopes, {SEND}) == {"get_me": (READ,), "create_issue": (READ,)}
    assert grants.lacking(spec().tool_scopes, {READ, SEND}) == {}


def test_a_tool_the_spec_names_no_scope_for_lacks_the_cards_missing_scopes_while_the_grant_is_short_of_the_card():
    rows = [("get_me", (READ,))]
    card = (READ, SEND)
    assert grants.lacking(rows, {READ}, tools=("get_me", "create_issue"), card=card) == {"create_issue": (SEND,)}, "nothing says what it needs, so it waits for the whole card"
    assert grants.lacking(rows, {READ, SEND}, tools=("get_me", "create_issue"), card=card) == {}
    assert grants.lacking(rows, None, tools=("create_issue",), card=card) == {}, "a grant nobody knows leaves nothing off"
    assert grants.lacking(None, {READ}, tools=("create_issue",), card=card) == {}, "a spec that seals no scope narrows nothing"
    assert grants.lacking(rows, {READ}, tools=("create_issue",)) == {}, "without the card there is nothing to be short of"


def test_a_grant_nobody_knows_leaves_nothing_out_and_a_spec_that_names_no_scope_offers_every_tool():
    assert grants.lacking(spec().tool_scopes, None) == {}, "not asking hostd is not a reason to switch tools off: hostd decides at the start"
    assert grants.lacking(WorkloadSpec.from_dict(widgets.spec_dict()).tool_scopes, set()) == {}


def test_a_room_within_a_grant_offers_the_tools_the_grant_covers_and_keeps_the_owners_settings():
    room = roomspec.stored_room(spec(), widgets.TOOLS, Settings.from_dict(SETTINGS))
    assert room.tools == ("get_me", "create_issue")
    within = room.within({READ})
    assert within.tools == ("get_me",) and within.spec == room.spec, "the room, and so the digest the ticket is on, is the same"
    assert room.within(None).tools == room.tools and room.within({READ, SEND}).tools == room.tools
    assert room.within(set()).tools == ()


def test_a_room_drops_a_tool_with_no_scopes_of_its_own_while_the_grant_is_short_of_its_signin():
    row = {"name": "widgets-token", "kind": "oauth", "service": "x", "scopes": [READ, SEND]}
    only_get_me = seal(WorkloadSpec.from_dict({**widgets.spec_dict(), "secrets": [row], "tool_scopes": {"get_me": [READ]}}))
    room = roomspec.stored_room(only_get_me, widgets.TOOLS, Settings.from_dict(SETTINGS))
    assert room.tools == ("get_me", "create_issue")
    assert room.within({READ}).tools == ("get_me",) and room.within({READ, SEND}).tools == room.tools


def test_the_owners_off_stays_off_whatever_the_grant_holds():
    off = Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "get_me": "off"}})
    room = roomspec.stored_room(spec(), widgets.TOOLS, off)
    assert room.tools == ("create_issue",) and room.within({READ, SEND}).tools == ("create_issue",)


def test_a_room_whose_every_tool_the_grant_leaves_out_is_still_a_room_that_offers_none():
    room = roomspec.stored_room(spec(), widgets.TOOLS, Settings.from_dict({**SETTINGS, "tools": {**SETTINGS["tools"], "get_me": "off"}}))
    assert room.within({READ}).tools == ()


def entry(**tool_rules):
    raw = widgets.entry_dict()
    server = raw["block"]["servers"]["widgets"]
    server["secrets"] = [{"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"},
                         {"name": "google", "kind": "oauth", "service": "google", "scopes": [READ, SEND]}]
    server["tools"] = tool_rules
    return parse_entry(raw)


def proposed(item):
    return entryspec.propose(item, "ab" * 32, widgets.TOOLS, "cd" * 32, item.tier, origin.of("checked:widgets"))[0]


def test_an_entrys_scopes_are_sealed_in_the_spec_for_the_tools_that_name_some_and_for_no_other():
    made = proposed(entry(get_me={"direction": "read", "scopes": [READ]}, create_issue={"direction": "send", "scopes": [READ, SEND]}))
    assert made.tool_scopes == (("create_issue", (READ, SEND)), ("get_me", (READ,)))
    bare = proposed(entry(get_me={"direction": "read"}))
    assert bare.tool_scopes is None and "tool_scopes" not in bare.to_dict()


def test_the_scopes_are_in_the_digest_so_a_change_of_them_is_another_spec():
    one = proposed(entry(get_me={"direction": "read", "scopes": [READ]}))
    other = proposed(entry(get_me={"direction": "read", "scopes": [READ, SEND]}))
    assert one.identity.digest != other.identity.digest


def test_an_entry_that_names_scopes_for_a_tool_its_server_never_advertised_is_no_spec():
    with pytest.raises(SpecError, match="did not advertise"):
        proposed(entry(nothing={"scopes": [READ]}))
