"""Hermetic by construction, as the root guards are, for the one service the console's pages now ask."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _the_console_never_reaches_a_live_rooms_broker(monkeypatch):
    """A plugin's page asks the rooms broker why its last start was refused."""
    monkeypatch.setenv("OPENASSIST_ROOMS_URL", "http://127.0.0.1:1")
