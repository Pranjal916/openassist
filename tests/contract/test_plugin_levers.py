"""The class levers a plugin tool answers to are one table in two places."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.plugins.domain.levers import levers_of, refused_by
from core.plugins.domain.workload_spec import Direction

TABLE = json.loads((Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "plugin-levers.json").read_text(encoding="utf-8"))


def test_the_table_has_a_row_for_every_direction_with_and_without_a_host():
    assert {(Direction(row["direction"]), row["hosted"]) for row in TABLE["rows"]} == {(d, h) for d in Direction for h in (True, False)}


@pytest.mark.parametrize("row", TABLE["rows"], ids=lambda row: f"{row['direction']}-{'hosted' if row['hosted'] else 'hostless'}")
def test_the_console_answers_each_row_as_the_sentinels_table_does(row):
    assert levers_of(Direction(row["direction"]), row["hosted"]) == tuple(row["levers"])


def test_the_first_lever_set_to_deny_is_the_one_named():
    assert refused_by(Direction.WRITE, True, {"send", "write"}) == "write"
    assert refused_by(Direction.WRITE, True, {"send"}) == "send"
    assert refused_by(Direction.WRITE, False, {"send"}) is None
    assert refused_by(Direction.SEND, False, {"send"}) == "send"
    assert refused_by(Direction.READ, True, {"read", "write", "send", "shell"}) is None, "a read answers to no lever"
