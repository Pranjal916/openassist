"""Each test's own policy overlay: an accept writes the owner's skill grants there (`core.skills.grants`)."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def own_policy_overlay(tmp_path, monkeypatch):
    from core.security import rails

    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "own-policy-overlay.json"))
    rails.forget()
    yield
    rails.forget()
