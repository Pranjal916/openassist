"""The lever rows on Settings are the families the gateway validates (docs/specs/3-gateway.md, "Ask levers")."""

from __future__ import annotations

import json
from pathlib import Path

from core.settings import selfmanage
from core.settings import store

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = json.loads((ROOT / "gateway" / "testdata" / "ask-levers.json").read_text(encoding="utf-8"))["families"]


def test_the_rows_are_the_families_the_gateway_validates():
    assert {family for family, _label, _help in store.ASK_FAMILIES} == set(CONTRACT)
    assert {key.removeprefix("ask.") for key in store.registry() if key.startswith("ask.")} == set(CONTRACT)


def test_no_row_offers_a_word_the_gateway_would_refuse():
    for family, _label, _help in store.ASK_FAMILIES:
        row = store.registry()[f"ask.{family}"]
        assert set(row.choices) <= set(CONTRACT[family]), f"ask.{family} offers {row.choices}; the gateway takes {CONTRACT[family]}"
        assert row.default in CONTRACT[family]


def test_a_model_moves_none_of_them():
    assert {f"ask.{family}" for family in CONTRACT} <= selfmanage.DENIED
