"""A plugin tool's card carries the effect its plugin's accepted spec seals for it."""

from __future__ import annotations

import importlib
import types

from core.plugins.domain.workload_spec import Direction


importlib.import_module("core.security.approvals")  # first: `approvals` is every caller's import home (a cycle otherwise)
queue_mod = importlib.import_module("core.security.approval_queue")


class _Store:
    origin = None

    def read(self, name):
        if name != "telegram":
            return None
        return types.SimpleNamespace(
            spec=types.SimpleNamespace(origin=self.origin, directions=(("delete_message", Direction.WRITE), ("edit_message", Direction.WRITE), ("get_chat", Direction.READ))),
            tools=[{"name": "delete_message", "annotations": {"destructiveHint": True}}, {"name": "edit_message"}, {"name": "get_chat"}])


def test_a_plugin_tool_card_carries_its_sealed_effect(monkeypatch):
    monkeypatch.setattr(queue_mod.policystore, "files", lambda: _Store())
    rows = [
        {"kind": "plugin_tool", "plugin": "telegram", "tool": "mcp__telegram__delete_message"},
        {"kind": "plugin_tool", "plugin": "telegram", "tool": "mcp__telegram__edit_message"},
        {"kind": "plugin_tool", "plugin": "telegram", "tool": "mcp__telegram__send_message"},
        {"kind": "plugin_tool", "plugin": "slack", "tool": "mcp__slack__post_message"},
        {"kind": "other", "plugin": None, "tool": "bash"},
        {"kind": "task_create", "plugin": None, "tool": "task"},
    ]
    queue_mod._seal_effects(rows)
    assert [r["effect"] for r in rows] == ["write", "write", None, None, None, None]
    assert [r["destructive"] for r in rows] == [True, False, False, False, False, False]
    monkeypatch.setattr(_Store, "origin", "registry:ai.example/telegram")
    queue_mod._seal_effects(rows)
    assert [r["destructive"] for r in rows] == [True, True, False, False, False, False], "off the checked list, no hint is destructive"
