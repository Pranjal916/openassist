"""A plugin's secrets are laid out by its spec: `WorkloadSpec.secrets`, sealed with the spec like `launch`."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.plugins.app import roomspec
from core.plugins.domain.canonical import SpecError, intact, seal
from core.plugins.domain import block, secret
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.workload import layout
from tests.plugins import widgets

GOOGLE_ROW = {"name": "google", "kind": "oauth", "service": "google", "scopes": ["gmail.readonly", "calendar.readonly"],
              "path": "/tmp/creds/{{account}}.json", "template": '{"token": "{{token}}", "expiry": "{{expiry}}"}'}
TOKEN_ROW = {"name": "widgets-token", "kind": "token", "var": "WIDGETS_TOKEN"}


def spec_of(*rows: dict, names: list[str] | None = None) -> WorkloadSpec:
    return WorkloadSpec.from_dict({**widgets.spec_dict(), "secret_names": names if names is not None else [r["name"] for r in rows],
                                   "secrets": list(rows)})


def settings() -> Settings:
    return Settings.from_dict({"tools": {"get_me": "allow", "create_issue": "ask", "search_code": "off"}, "tier_override": None,
                               "runtime": None, "files": []})


def test_the_rows_are_the_blocks_and_one_parser_reads_both():
    assert secret.Secret is block.Secret and secret.SecretKind is block.SecretKind
    (row,) = spec_of(GOOGLE_ROW).secrets
    (from_block,) = block.parse({"version": 1, "servers": {"widgets": {"image": widgets.spec_dict()["image"], "secrets": [GOOGLE_ROW]}}}).servers[0].secrets
    assert row == from_block and row.to_dict() == GOOGLE_ROW


@pytest.mark.parametrize("row", [
    {"name": "t", "kind": "cookie"}, {"name": "t", "kind": "token", "surprise": 1}, {"name": "t", "kind": "token", "path": "/etc/shadow"},
    {"name": "t", "kind": "token", "path": "/tmp/../etc/x"}, {"name": "t", "kind": "token", "scopes": ["a"]},
    {"name": "t", "kind": "oauth", "service": "google"}, {"name": "t", "kind": "token", "template": "raw"},
    {"name": "t", "kind": "token", "var": "HTTPS_PROXY"}, {"name": "t", "kind": "token", "path": "/tmp/t", "template": '{"a": "{{account}}"}'},
    {"name": "t", "kind": "token", "path": "/tmp/t", "template": "not json"},
    {"name": "t", "kind": "oauth", "service": "google", "scopes": [], "path": "/tmp/{{token}}"},
    {"name": "t", "kind": "oauth", "service": "google", "scopes": []},       # a grant that names nothing is every grant to hostd
])
def test_a_row_the_block_would_refuse_the_spec_refuses_too(row):
    with pytest.raises(ValueError):
        block.parse({"version": 1, "servers": {"widgets": {"image": widgets.spec_dict()["image"], "secrets": [row]}}})
    with pytest.raises(ValueError):
        spec_of(row)


def test_the_names_are_the_rows_names_exactly():
    assert spec_of(TOKEN_ROW).secret_names == ("widgets-token",)
    for names in (["widgets-token", "extra"], [], ["other"], ["widgets-token", "widgets-token"]):
        with pytest.raises(ValueError, match="secret_names|twice"):
            spec_of(TOKEN_ROW, names=names)
    with pytest.raises(ValueError, match="twice"):
        spec_of(TOKEN_ROW, TOKEN_ROW)


def test_a_spec_with_the_rows_prints_them_in_the_one_spelling_and_one_without_prints_none():
    spec = spec_of(TOKEN_ROW, GOOGLE_ROW, names=["widgets-token", "google"])
    assert spec.to_dict()["secrets"] == [TOKEN_ROW, GOOGLE_ROW] and WorkloadSpec.from_dict(spec.to_dict()) == spec
    bare = WorkloadSpec.from_dict(widgets.spec_dict())
    assert bare.secrets is None and "secrets" not in bare.to_dict()


def test_the_layout_is_sealed_with_the_spec():
    sealed = seal(spec_of(TOKEN_ROW))
    assert intact(sealed)
    for change in ({**TOKEN_ROW, "var": "OTHER_NAME"}, {**TOKEN_ROW, "path": "/tmp/elsewhere"}, {**TOKEN_ROW, "kind": "oauth",
                   "service": "google", "scopes": ["gmail.readonly"]}):
        moved = WorkloadSpec.from_dict({**sealed.to_dict(), "secrets": [change]})
        assert not intact(moved), f"a layout edited after it was sealed is still whole: {change}"
    gone = WorkloadSpec.from_dict({k: v for k, v in sealed.to_dict().items() if k != "secrets"})
    assert not intact(gone), "removing the rows is an edit too"


def test_a_stored_room_carries_its_specs_rows_and_the_digest_the_ticket_is_on_covers_them():
    one = roomspec.stored_room(seal(spec_of(TOKEN_ROW)), widgets.TOOLS, settings())
    other = roomspec.stored_room(seal(spec_of({**TOKEN_ROW, "var": "OTHER_NAME"})), widgets.TOOLS, settings())

    assert one.secrets == (secret.Secret("widgets-token", secret.SecretKind.TOKEN, var="WIDGETS_TOKEN"),)
    assert one.spec.secret_names == ("widgets-token",)
    assert one.spec.workload != other.spec.workload and one.spec.spec_digest != other.spec.spec_digest, (
        "a layout changed in the store must be another room, so that a ticket for the old one buys nothing")


def test_a_stored_room_of_a_spec_with_no_rows_has_none_and_each_secret_gets_the_default_place():
    room = roomspec.stored_room(seal(WorkloadSpec.from_dict(widgets.spec_dict())), widgets.TOOLS, settings())
    assert room.secrets == () and room.spec.secret_names == ("widgets-token",)


def test_an_install_room_and_the_old_lanes_room_hold_no_rows():
    entry = block.parse_entry(widgets.entry_dict())
    assert roomspec.install_room(entry, "ab" * 32).secrets == ()


def test_a_row_is_the_place_the_rooms_broker_lays_the_file_at():
    (row,) = spec_of(GOOGLE_ROW).secrets
    assert row.place() == layout.Place("google", "oauth", path=GOOGLE_ROW["path"], template=GOOGLE_ROW["template"])
    assert layout.Place.from_dict(row.place().to_dict()) == row.place(), "what hostd sends is what the broker reads"


def test_a_sealed_spec_whose_names_are_not_its_rows_is_not_a_room():
    """`from_dict` holds the two together; a spec built some other way and sealed whole is held by the room's derivation too."""
    spoiled = seal(replace(spec_of(TOKEN_ROW), secret_names=("someone-else",)))
    assert intact(spoiled)
    with pytest.raises(SpecError, match="secret"):
        roomspec.stored_room(spoiled, widgets.TOOLS, settings())


