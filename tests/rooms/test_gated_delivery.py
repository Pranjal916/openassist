"""One function decides how a room's secrets are laid out and whether the room starts behind the gate volume; the broker and the journey's room both call it."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from core.rooms.app.gated import deliver
from core.workload.layout import File, Place
from tests.deploy import journey_view

REPO = Path(__file__).resolve().parents[2]
PAT = [Place("pat", "token", var="API_TOKEN")]


@pytest.mark.parametrize(("shell", "gated"), [(False, True), (True, False), (None, False)])
def test_only_an_image_found_to_have_no_shell_starts_behind_the_gate(shell, gated):
    delivery = deliver(PAT, {"pat": "synthetic"}, {}, shell)
    assert delivery.files and delivery.busybox is gated


def test_a_room_with_no_secret_file_needs_no_gate_even_on_an_image_with_no_shell():
    assert deliver([], {}, {}, False).busybox is False


@pytest.mark.parametrize(("shell", "gated"), [(False, True), (True, False), (None, False)])
def test_a_file_the_trust_step_adds_is_a_file_for_the_gate_to_wait_on(shell, gated):
    """No secret at all, and only the pinned certificate's file: it is added before the gate is decided."""
    added = deliver([], {}, {}, shell, trust=lambda delivery: replace(delivery, files=(File("/tmp/ca.pem", "pem"),)))
    assert added.files and added.busybox is gated


def test_the_broker_and_the_journeys_room_start_through_it():
    journey = journey_view.load()
    for name, text in (("broker", (REPO / "core/rooms/app/broker.py").read_text()), ("journey", journey._PLUGIN_ROOM)):
        assert "deliver(" in text and "busybox=True" not in text, f"the {name} decides the gate itself"
