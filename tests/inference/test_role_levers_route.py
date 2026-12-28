"""The model lever is read: `models.chain` decides who answers, for a turn and for a job."""

from __future__ import annotations

import pytest

from core.config import routing as dial_mod
from core.agent.loop import run as run_mod


def _dial(models) -> dial_mod.Dial:
    """A real dial over a hand-built `models` block: the resolution is under test, not the storage."""
    return dial_mod.Dial({"models": models})


def test_the_shipped_catalog_still_marks_that_row_as_on_this_machine():
    from core.config import roles as roles_mod
    from core.security import admission as admission_mod

    rows = {r.get("slug"): r for r in admission_mod.catalog()}
    assert rows[roles_mod.LOCAL_PROVIDER_SLUG].get("on_machine") is True
    assert not any(r.get("on_machine") for slug, r in rows.items()
                   if slug != roles_mod.LOCAL_PROVIDER_SLUG), (
        "a second catalog row claims to be on this machine; the literal names only one")


def test_an_unknown_slug_takes_the_lane_that_fails_closed():
    """Anything but the on-machine row takes the provider lane, where admission fails closed."""
    from core.config import roles as roles_mod

    assert roles_mod.on_machine_value("no-such-provider/x") is False
    assert roles_mod.on_machine_value("ollama-local/qwen3.8") is True


def test_the_plumbing_never_runs_on_the_chat_model(monkeypatch):
    """Utility work passes `model.local_default()`, the machine's own endpoint, whatever the chain names."""
    from core.config import routing as dial_mod
    from core.inference import model as model_mod
    from core.inference import modelcache

    monkeypatch.setattr(dial_mod, "current", lambda: _dial({"chain": ["openai/gpt-4o"]}))
    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: ())
    assert model_mod.local_default() is None


class _Request:
    def __init__(self, interactive=True):
        self.interactive = interactive


@pytest.mark.parametrize("jobs", ["ollama-local/qwen3.8", "same-as-chat", "auto", "", None])
def test_a_job_runs_on_the_chain_whatever_a_stale_jobs_key_says(jobs):
    """There is no second model lever: a stale `models.jobs` picks nothing."""
    dial = _dial({"chain": ["openai/gpt-4o"], **({"jobs": jobs} if jobs is not None else {})})
    assert run_mod._role_chain(dial, _Request(interactive=False)).members == (("openai", "gpt-4o"),)


@pytest.mark.parametrize("value", [[], "auto", ["nonsense-with-no-slash"], None, "openai/x"])
def test_an_unset_or_malformed_chain_names_nobody(value):
    """Nothing silently picks a model for a chain the owner did not name."""
    assert run_mod._role_chain(_dial({"chain": value}), _Request()).members == ()


def test_a_repeated_member_is_asked_once():
    """A member named twice is one member of the chain."""
    assert _dial({"chain": ["a/x", "a/x", "b/y"]}).model_chain("chat") == (("a", "x"), ("b", "y"))


def test_the_turns_own_pick_beats_the_role_and_has_no_fallback():
    """The owner named the model, so the route carries no chain to fall back on."""
    from core.inference import router as router_mod
    from core.types import TaskSpec

    route = router_mod.route(TaskSpec(goal="g", raw="g"), policy=router_mod.Policy(
        provider=("openai", "gpt-4o"), chain=(("ollama-local", "qwen3.8"),)))
    assert (route.adapter, route.model, route.chain) == ("provider:openai", "gpt-4o", ())
