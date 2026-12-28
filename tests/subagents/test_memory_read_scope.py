"""The `memory-read` scope: a chat can hand a child the notes and nothing else."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent import specs
from core.security import rails
from core.agent.subagents import spawn as spawn_mod

REPO = Path(__file__).resolve().parents[2]
POLICY = json.loads((REPO / "config/policy.json").read_text(encoding="utf-8"))


def test_memory_read_offers_the_three_read_tools_and_nothing_else():
    assert POLICY["scopes"]["memory-read"] == {
        "tools": ["memory_search", "memory_read", "recall_output"]}
    assert "memory-read" in rails.scope_names()
    for forbidden in ("memory_write", "memory_edit_head", "delete_note", "move_note", "web_fetch",
                      "web_search", "spawn", "bash"):
        assert forbidden not in POLICY["scopes"]["memory-read"]["tools"]


def test_the_spawn_tool_names_the_scopes_a_turn_may_use():
    spawn = next(s for s in specs.TOOL_SPECS if s["function"]["name"] == "spawn")
    said = spawn["function"]["parameters"]["properties"]["scope"]["description"]
    assert "memory-read" in said


def test_an_unknown_scope_answers_with_the_list_and_the_nearest():
    with pytest.raises(spawn_mod.SpawnRefused) as refused:
        spawn_mod.SubagentSpec.from_arguments({"task": "t", "title": "t", "scope": "memory"})
    text = str(refused.value)
    assert "memory-read" in text and "did you mean 'memory-read'" in text and "curate" in text
    with pytest.raises(spawn_mod.SpawnRefused) as far:
        spawn_mod.SubagentSpec.from_arguments({"task": "t", "title": "t", "scope": "zzzz"})
    assert "did you mean" not in str(far.value) and "the scopes are:" in str(far.value)
    assert spawn_mod.SubagentSpec.from_arguments(
        {"task": "t", "title": "t", "scope": "memory-read"}).scope == "memory-read"
