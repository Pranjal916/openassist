"""A subagent's folder under the workspace is named for its turn, so two turns never share one."""

from __future__ import annotations

from core.agent import bash as bash_mod
from core.security import turn as turn_mod
from core.agent.subagents import slots as slots_mod

SAME_PREFIX = ("task-leg:aaaaaaaa-1111", "task-leg:bbbbbbbb-2222")


def test_two_task_occurrences_get_two_folders():
    first, second = (slots_mod.workdir_name(trace) for trace in SAME_PREFIX)
    assert first != second
    assert first == "runs/aaaaaaaa" and second == "runs/bbbbbbbb"


def test_the_folder_is_the_turns_short_id_for_any_trace():
    for trace in ("0123456789abcdef", "task-leg:0123456789abcdef", "x"):
        assert slots_mod.workdir_name(trace) == f"runs/{turn_mod.short_id(trace)}"


def test_a_background_task_stands_in_its_own_folder(monkeypatch, tmp_path):
    monkeypatch.setenv(bash_mod.WORKSPACE_ENV, str(tmp_path))
    monkeypatch.setattr("core.agent.subagents.tasks.parent_of", lambda conn, trace: "parent")
    assert bash_mod._bash_cwd(None, "task-leg:cccccccc-3333") == tmp_path / "runs" / "cccccccc"
