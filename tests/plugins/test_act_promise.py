"""The Act sentences' plugin clause."""

from __future__ import annotations

import json
from pathlib import Path

from core.plugins.domain.effects import start
from core.plugins.domain.settings import Posture
from core.plugins.domain.workload_spec import Direction, Tier

PROMISE = json.loads((Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "act-promise.json").read_text())


#: The asks clause this file proves: the one whose `proved_by` names it.
CLAUSE = next(c for s in PROMISE["sentences"] for c in s.get("clauses", []) if c.get("proved_by") == "tests/plugins/test_act_promise.py")


def test_the_plugin_clause_is_in_the_sentence_a_person_reads():
    assert CLAUSE["words"] in PROMISE["asks"]
    assert CLAUSE["want"] == "ask"


def test_every_plugin_tool_that_changes_or_sends_starts_at_ask():
    for tier in Tier:
        for how in (Direction.WRITE, Direction.SEND):
            assert start(how, tier) is Posture.ASK, (how, tier)
