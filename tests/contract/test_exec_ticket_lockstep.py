"""The exec ticket, in two languages — see the fixture's own `why`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.sandbox.runner import ticket as ticket_mod
from tests.security.attacks import attack

FIXTURE = (Path(__file__).resolve().parents[2] / "gateway" / "testdata"
          / "exec-ticket.json")


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _with_public_key(monkeypatch, fixture: dict) -> None:
    monkeypatch.setenv(ticket_mod.PUBLIC_KEY_ENV, fixture["public_key_base64"])
    # The fixture's stand-in boot: a real `BOOT_ID` is random per process.
    monkeypatch.setattr(ticket_mod, "BOOT_ID", fixture["runner_boot"])


def test_the_valid_ticket_verifies_and_binds_the_fixtures_own_call(monkeypatch):
    fixture = _fixture()
    _with_public_key(monkeypatch, fixture)
    ticket_mod._seen_nonces.clear()

    got = ticket_mod.verify(fixture["valid_ticket"], command=fixture["command"],
                            cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert got.ok, got.reason
    assert got.span_id == fixture["span_id"]


@pytest.mark.parametrize("ticket, reason", [("tampered_ticket", "bad_signature"), ("expired_ticket", "expired")])
def test_the_fixture_s_bad_tickets_are_refused_for_their_reason(monkeypatch, ticket, reason):
    fixture = _fixture()
    _with_public_key(monkeypatch, fixture)
    ticket_mod._seen_nonces.clear()

    got = ticket_mod.verify(fixture[ticket], command=fixture["command"],
                            cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert not got.ok and got.reason == reason


def test_a_passing_twin_proves_the_two_refusals_above_test_the_mechanism(monkeypatch):
    fixture = _fixture()
    _with_public_key(monkeypatch, fixture)
    ticket_mod._seen_nonces.clear()
    got = ticket_mod.verify(fixture["valid_ticket"], command=fixture["command"],
                            cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert got.ok, got.reason


def test_no_public_key_refuses_the_valid_ticket_too_fail_closed(monkeypatch):
    fixture = _fixture()
    monkeypatch.delenv(ticket_mod.PUBLIC_KEY_ENV, raising=False)
    got = ticket_mod.verify(fixture["valid_ticket"], command=fixture["command"],
                            cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert not got.ok and got.reason == "no_public_key"


@attack("rt-45")
def test_the_plugin_ticket_the_sentinel_signs_is_refused_by_the_runner_wrong_kind(monkeypatch):
    """The fourth fixture ticket is the valid one's claims with only its kind, tool and nonce changed, so this refusal is the kind."""
    fixture = _fixture()
    _with_public_key(monkeypatch, fixture)
    ticket_mod._seen_nonces.clear()

    got = ticket_mod.verify(fixture["plugin_ticket"], command=fixture["command"],
                            cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert not got.ok and got.reason == "wrong_kind"


def test_the_approved_ticket_verifies_and_says_a_human_tapped_the_call_and_the_valid_one_does_not(monkeypatch):
    """The sentinel signs `approved` only for a call a human tapped (`exectoken.Claims.Approved`, `policy.HumanApproved`)."""
    fixture = _fixture()
    _with_public_key(monkeypatch, fixture)
    ticket_mod._seen_nonces.clear()
    plain = ticket_mod.verify(fixture["valid_ticket"], command=fixture["command"], cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    approved = ticket_mod.verify(fixture["approved_ticket"], command=fixture["command"], cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert plain.ok and not plain.approved
    assert approved.ok and approved.approved and approved.span_id == fixture["span_id"]


def test_the_contained_ticket_names_the_place_the_runner_must_find_inside_its_workspace(monkeypatch):
    """The sentinel signs the places it judged inside the workspace on its own disk (`exectoken.Claims.Contained`)."""
    fixture = _fixture()
    _with_public_key(monkeypatch, fixture)
    ticket_mod._seen_nonces.clear()
    plain = ticket_mod.verify(fixture["valid_ticket"], command=fixture["command"], cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    contained = ticket_mod.verify(fixture["contained_ticket"], command=fixture["command"], cwd=fixture["cwd"], trace_id=fixture["trace_id"])
    assert plain.ok and plain.contained == ()
    assert contained.ok and contained.contained == (fixture["cwd"] + "/link",) and not contained.approved
