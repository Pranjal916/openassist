"""A recorded tools/list of a real 17-tool MCP server and the sealed workload that pins it: the vectors the tools pin and the seal are worked out against."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "tests/plugins/golden"


def recorded_tools() -> list[dict]:
    """The 17 tools one real MCP server advertises (its provenance is the `recorded` field), recorded from its source and not by running it."""
    return copy.deepcopy(json.loads((GOLDEN / "recorded-tools-list.json").read_text(encoding="utf-8"))["tools"])


@pytest.fixture(autouse=True)
def own_policy_overlay(tmp_path, monkeypatch):
    """Each test's own policy overlay: an accept writes the owner's skill grants there (`core.skills.grants`)."""
    from core.security import rails

    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "own-policy-overlay.json"))
    rails.forget()
    yield
    rails.forget()
