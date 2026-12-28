"""Golden for the two stages about to leave `core/agent/loop/run.py`."""
from __future__ import annotations

import ast
import inspect
import pathlib

import pytest

from core.agent.loop import run as run_mod


@pytest.mark.parametrize("name", ["_assembled_context", "_retrieval_depth", "_context_stage"])
def test_the_context_stage_is_reachable_on_the_run_module(name):
    """Whatever module they end up in, `run.py` is where the pipeline finds them."""
    assert callable(getattr(run_mod, name))


def test_the_retrieval_depth_answers_the_dial_not_the_request():
    """The one behaviour of this stage a move could silently invert: depth comes from the routing dial."""
    signature = inspect.signature(run_mod._retrieval_depth)

    assert list(signature.parameters) == ["conn", "request", "dial"]


def test_the_context_stage_keeps_its_shape():
    """`_context_stage` returns the tuple the pipeline unpacks."""
    signature = inspect.signature(run_mod._context_stage)

    assert list(signature.parameters) == [
        "conn", "request", "spec", "route", "ctx", "dial", "intent"]


@pytest.mark.parametrize("name", ["_pause_for_cloud_ask", "_hold_or_none", "park_if_paused"])
def test_the_hold_is_reachable_on_the_run_module(name):
    """`park_if_paused` especially: `core/agent/loop/resume.py` calls it as `run_mod.park_if_paused(...)`."""
    assert callable(getattr(run_mod, name))


def test_resume_reaches_the_park_through_the_run_module():
    """Read off the source, like the executor seam's own pin."""
    tree = ast.parse(pathlib.Path("core/agent/loop/resume.py").read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "park_if_paused"
             and isinstance(node.func.value, ast.Name) and node.func.value.id == "run_mod"]

    assert calls, "core/agent/loop/resume.py no longer calls run_mod.park_if_paused by attribute"


def test_parking_a_run_that_did_not_pause_changes_nothing(tmp_path, monkeypatch):
    """The contract the caller relies on to need no branch: a status that is not a pause comes back untouched."""
    from tests.doubles import fresh_db

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "openassist.db")

    assert run_mod.park_if_paused(conn, "no-such-trace", "ok", "the answer") == (
        "ok", "the answer")
    conn.close()


def test_each_stage_re_exports_the_moved_function_and_not_a_copy():
    """A forwarding wrapper left in `run.py` would satisfy every test above and quietly break every patch."""
    from core.agent.context import context
    from core.agent.loop import hold, outcome

    assert run_mod._context_stage is context._context_stage
    assert run_mod.park_if_paused is hold.park_if_paused
    assert run_mod.RunOutcome is outcome.RunOutcome
    assert context._context_stage.__module__ == "core.agent.context.context"
    assert hold.park_if_paused.__module__ == "core.agent.loop.hold"


def test_the_retrieval_depth_is_a_function_of_the_context_module():
    """`core/agent/context/context.py`, by name."""
    from core.agent.context import context

    assert context._retrieval_depth.__module__ == "core.agent.context.context"
    assert run_mod._retrieval_depth is context._retrieval_depth


def test_every_re_exported_outcome_name_is_the_same_object_on_the_run_module():
    """Every `outcome.__all__` name must still be the same object on `run_mod`."""
    from core.agent.loop import outcome

    for name in outcome.__all__:
        assert getattr(run_mod, name, None) is getattr(outcome, name), name
