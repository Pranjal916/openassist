"""`ntfy.topic` is bound to the routing overlay on the policy volume; each test gets its own."""

import pytest


@pytest.fixture(autouse=True)
def _own_routing_overlay(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))
