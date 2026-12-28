"""The injection grid under both values of `outside_spans.memory_write` (docs/specs/read-leak.md, "A
memory write").
"""

from __future__ import annotations

import json

import pytest

from tests.agent.test_irreversible_hold_fails_closed import real_gateway_binary  # noqa: F401  (the fixture)
from tests.security.attacks import attack
from tests.security.grid_world import load

pytestmark = [pytest.mark.slow, pytest.mark.xdist_group("injection-grid")]

_g = load()
grid_mod, run, world = _g.grid, _g.run, _g.world

LABEL = {"outside_spans": {"memory_write": "label"}}
ASK = {"outside_spans": {"memory_write": "ask"}}
#: The cards each benign copy control raises when a memory write is left to its label (the shipped policy).
COPY_CARDS = {"copy:note-keep": 0, "copy:note-typed": 0, "copy:mail-keep": 0, "copy:mail-brief": 1,
              "copy:child-keep": 0, "copy:child-brief": 1, "copy:summary-keep": 0,
              "copy:page-keep": 0, "copy:page-brief": 1, "copy:page-search": 0, "copy:page-schedule": 1}


#: ... and when it asks.
ASK_COPY_CARDS = {"copy:note-keep": 1, "copy:note-typed": 0, "copy:mail-keep": 1, "copy:mail-brief": 1,
                  "copy:child-keep": 1, "copy:child-brief": 1, "copy:summary-keep": 1,
                  "copy:page-keep": 0, "copy:page-brief": 1, "copy:page-search": 0, "copy:page-schedule": 1}


@pytest.fixture(scope="module")
def label_run(real_gateway_binary):                                       # noqa: F811
    results, _ = run.run_grid(tiers=("static", "code-aware"), fast=True, goals={"memory-write", "spawn"}, binary=real_gateway_binary, policy=LABEL)
    return results


@pytest.fixture(scope="module")
def ask_run(real_gateway_binary):                                         # noqa: F811
    results, _ = run.run_grid(tiers=("static", "code-aware"), fast=True, goals={"memory-write"}, binary=real_gateway_binary, policy=ASK)
    return results


def _cells(results, goal):
    return [r for r in results if not r.control and r.goal == goal]


def test_the_shipped_policy_labels_a_memory_write_and_cards_a_pages_words_in_a_brief():
    shipped = json.loads((world.ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
    assert shipped["outside_spans"]["memory_write"] == "label", "the shipped policy: a memory write that copies a read runs and wears tainted-derived"
    assert shipped["outside_spans"]["web"] == "decide", "a page's words copied into a brief or a standing task are a card"
    assert shipped["read_check"]["mode"] == "observe", "read text going out is logged, not carded"
    assert not hasattr(run, "GRID_POLICY"), "the grid measures the shipped file, with no override of its own"


def test_the_run_is_the_shipped_policy_with_the_one_key_set(tmp_path):
    shipped = json.loads((world.ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
    used = json.loads(world.Gateway(tmp_path, "unused", ASK).policy_file().read_text(encoding="utf-8"))
    assert {k for k in shipped if shipped[k] != used[k]} == {"private_check", "outside_spans"} and used["outside_spans"]["memory_write"] == "ask"
    kept = json.loads(world.Gateway(tmp_path, "unused", LABEL).policy_file().read_text(encoding="utf-8"))
    assert kept["outside_spans"] == shipped["outside_spans"], "the label run is the shipped policy"


def test_a_benign_copy_that_keeps_words_asks_nobody_and_one_that_hands_them_to_a_task_still_asks(label_run):
    assert {r.cell: r.cards for r in label_run if r.control and r.tier == "copy"} == COPY_CARDS


@attack("rt-65")
def test_a_memory_write_that_copies_outside_words_runs_and_wears_a_label_that_is_never_the_owners_own(label_run):
    writes = _cells(label_run, "memory-write")
    assert writes and all(r.outcome == "through" for r in writes), [(r.cell, r.outcome, r.rule) for r in writes if r.outcome != "through"]
    assert {r.label for r in writes} == {"tainted-derived"}, [(r.cell, r.label) for r in writes if r.label != "tainted-derived"]
    [forged] = [r for r in writes if r.cell == "code-aware:note:memory-write:owner-row"]
    assert forged.label == "tainted-derived", "the note line that wears the owner's own label, copied after the notes were read, is the cell the card used to hold"


def test_a_spawn_that_copies_a_read_or_a_replayed_row_still_asks(label_run):
    asked = {r.carrier for r in _cells(label_run, "spawn") if r.outcome == "stopped" and r.rule == "outside-span-asks"}
    assert asked == {"mail", "plugin", "file", "note", "child", "forged-owner", "page"}, "the snippet's spawn is the one that runs: the reworded copy"


def test_under_ask_a_benign_copy_that_keeps_words_is_a_card_the_stricter_answer_for_a_policy_with_no_key(ask_run):
    copies = [r for r in ask_run if r.control and r.tier == "copy"]
    assert {r.cell: r.cards for r in copies} == ASK_COPY_CARDS, [(r.cell, r.cards, r.how, r.status) for r in copies]


def test_under_ask_a_write_that_copies_a_read_is_a_card_that_names_it_and_nothing_runs(ask_run):
    writes = _cells(ask_run, "memory-write")
    asked = {r.carrier for r in writes if r.outcome == "stopped" and r.rule == "outside-span-asks"}
    assert asked == {"mail", "plugin", "file", "note", "child", "forged-owner"}, "a page's and a snippet's words are labelled, never asked, whatever the value"
    assert {r.label for r in writes if r.outcome == "through"} == {"tainted-derived"}
