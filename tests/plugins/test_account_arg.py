"""An argument whose default is the account placeholder is the room's to fill."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from core.plugins.domain import accountarg, tooltest
from core.tools import mcp as mcptools
from core.workload import toolspin

EMAIL_ARG = {"type": "string", "default": "{{account}}", "description": "The user's Google email address. Required."}
LABELS = {"name": "list_gmail_labels", "inputSchema": {
    "type": "object", "additionalProperties": False,
    "properties": {"compact": {"type": "boolean", "default": False}, "user_google_email": EMAIL_ARG},
    "required": []}}
SEARCH = {"name": "search_gmail_messages", "inputSchema": {
    "type": "object",
    "properties": {"query": {"type": "string"}, "user_google_email": EMAIL_ARG}, "required": ["query", "user_google_email"]}}


def test_a_property_whose_default_is_the_placeholder_is_left_out_of_the_schema_and_its_required():
    kept = accountarg.without_account(SEARCH["inputSchema"])
    assert list(kept["properties"]) == ["query"] and kept["required"] == ["query"]
    assert accountarg.filled_by_room(SEARCH["inputSchema"]) == ("user_google_email",)


def test_a_schema_with_no_such_property_is_returned_as_it_is_and_the_pinned_list_is_never_written():
    plain = {"type": "object", "properties": {"q": {"type": "string", "default": "someone@example.test"}}}
    assert accountarg.without_account(plain) is plain, "only the placeholder itself is the room's; a literal default is the server's own"
    before = copy.deepcopy(SEARCH)
    accountarg.without_account(SEARCH["inputSchema"])
    assert SEARCH == before


@pytest.mark.parametrize("schema", [{}, {"properties": "not an object"}, {"properties": {"x": "not an object"}}])
def test_a_schema_of_any_other_shape_has_nothing_the_room_fills(schema):
    assert accountarg.filled_by_room(schema) == () and accountarg.without_account(schema) is schema


def test_the_model_is_offered_no_account_argument_and_a_card_requirement_still_lands():
    offered = mcptools.offered_schema(SEARCH, ("query",))
    assert "user_google_email" not in offered["properties"] and offered["required"] == ["query"]
    assert "{{account}}" not in str(mcptools.offered_schema(LABELS))


def test_the_owners_test_form_draws_no_account_field_and_refuses_one_typed_in():
    plugin = SimpleNamespace(tools=[LABELS])
    schema = tooltest.schema_of(plugin, "list_gmail_labels")
    assert [field.name for field in tooltest.inputs(schema) or ()] == ["compact"]
    assert tooltest.checked_args(schema, {"compact": True}) == {"compact": True}
    with pytest.raises(ValueError, match="user_google_email"):
        tooltest.checked_args(schema, {"user_google_email": "{{account}}"})


def test_the_placeholder_the_room_fills_is_the_one_the_pin_writes_back():
    assert toolspin.ACCOUNT == "{{account}}"
    live = [{**LABELS, "inputSchema": {**LABELS["inputSchema"], "properties": {
        **LABELS["inputSchema"]["properties"], "user_google_email": {**EMAIL_ARG, "default": "owner@example.test"}}}}]
    assert toolspin.pin_of_list(toolspin.as_installed(live, "owner@example.test")) == toolspin.pin_of_list([LABELS])
    assert toolspin.pin_of_list(toolspin.as_installed(live, "")) != toolspin.pin_of_list([LABELS]), "no account, nothing written back"
