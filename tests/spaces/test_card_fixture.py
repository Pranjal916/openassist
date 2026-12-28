"""The client's install page is tested against the card the server really sends for a space."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from core.spaces.adapters import templates as shipped

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "frontend" / "tests" / "fixtures" / "wire" / "space-cards.json"


def _generator():
    spec = importlib.util.spec_from_file_location("openassist_wire_space_cards", REPO / "deploy" / "wire-space-cards.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_the_space_card_fixture_is_what_the_generator_writes_today():
    assert FIXTURE.read_text(encoding="utf-8") == _generator().render(), (
        "frontend/tests/fixtures/wire/space-cards.json is not what `uv run python deploy/wire-space-cards.py` writes now: regenerate it")


def test_the_fixture_keeps_a_block_without_columns_and_a_card_for_every_template():
    cards = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(cards) == set(shipped.load(REPO / "config" / "spaces" / "templates"))
    blocks = [b for card in cards.values() for b in card["space"]["blocks"]]
    assert any("columns" not in b for b in blocks), "no shipped block lacks columns any more: the fixture no longer holds the client to the shape that crashed it"
    assert any("columns" in b for b in blocks)


TEMPLATES_FIXTURE = REPO / "frontend" / "tests" / "fixtures" / "wire" / "space-templates.json"


def test_the_templates_fixture_is_what_the_route_serves_today(monkeypatch):
    """The Discover and New space pages are tested against `GET /spaces/templates` as the console serves it to an owner whose lab file opts the homelab pack in."""
    from core.api.v1.spaces import space_templates
    from tests.plugins.labfile import PATH
    monkeypatch.setenv("OPENASSIST_LAB_FILE", str(PATH))
    served = space_templates()
    assert json.loads(TEMPLATES_FIXTURE.read_text(encoding="utf-8")) == served, (
        "frontend/tests/fixtures/wire/space-templates.json is not what GET /spaces/templates serves now: regenerate it from the route")
