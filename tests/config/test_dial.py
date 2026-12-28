"""The smartness dial — the numbers that decide how hard this plane tries."""

from __future__ import annotations

import json

import pytest

from core.config import routing as dial_mod


@pytest.fixture
def dial_files(tmp_path, monkeypatch):
    """Point the dial at a scratch config + overlay and clear the mtime cache."""
    config = tmp_path / "routing.json"
    overlay = tmp_path / "overlay.json"
    monkeypatch.setenv("OPENASSIST_ROUTING_PATH", str(config))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))

    def write(base: dict | None = None, over: dict | None = None):
        # The loader caches on (path, mtime); a test writing twice inside one filesystem
        # tick would otherwise read its own first version back.
        dial_mod._read.cache_clear()
        if base is not None:
            config.write_text(json.dumps(base), encoding="utf-8")
        if over is not None:
            overlay.write_text(json.dumps(over), encoding="utf-8")
        return dial_mod.current()

    return write


def test_the_shipped_file_picks_no_model():
    """Which model answers is the person's pick or `models.chain`."""
    import core.config.routing as fresh

    fresh._read.cache_clear()
    shipped = json.loads((fresh.config_path()).read_text(encoding="utf-8"))
    assert "tier_models" not in shipped and "tier_effort" not in shipped
    assert "models" not in shipped, "the shipped file names a model for a role"


def test_a_missing_dial_degrades_to_the_release_not_to_nothing(tmp_path, monkeypatch):
    """A config file this system cannot read must leave it behaving exactly as the build behaved — not unrouted."""
    monkeypatch.setenv("OPENASSIST_ROUTING_PATH", str(tmp_path / "absent.json"))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "absent-too.json"))
    dial_mod._read.cache_clear()

    dial = dial_mod.current()
    assert dial.model_chain("chat") == (), 'a missing dial invented a model for the chat role'
    assert dial.interactive_caps() == {}


def test_a_malformed_dial_is_not_a_dead_plane(tmp_path, monkeypatch):
    config = tmp_path / "routing.json"
    config.write_text("{not json at all", encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_ROUTING_PATH", str(config))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "absent.json"))
    dial_mod._read.cache_clear()

    dial = dial_mod.current()
    assert dial.model_chain("chat") == ()
    assert dial.interactive_caps() == {}


def test_the_overlay_wins_because_prod_cannot_edit_its_own_checkout(dial_files):
    """A dial turned by editing the tracked file would be reverted by the next upgrade."""
    dial = dial_files({"models": {"chain": ["openai/gpt-4o"]}},
                      {"models": {"chain": ["ollama-local/qwen3.8", "openai/gpt-4o"]}})
    assert dial.model_chain("chat") == (("ollama-local", "qwen3.8"), ("openai", "gpt-4o"))
    assert dial.model_chain("chat")[:1] == (("ollama-local", "qwen3.8"),)


def test_an_overlay_that_says_nothing_changes_nothing(dial_files):
    dial = dial_files({"interactive_caps": {"max_tool_calls": 80}}, {})
    assert dial.interactive_caps() == {"max_tool_calls": 80}


def test_the_overlay_can_set_the_model_call_cap(dial_files):
    dial = dial_files({"interactive_caps": {"max_tool_calls": 80}},
                      {"interactive_caps": {"max_model_calls": 200}})
    assert dial.interactive_caps() == {"max_model_calls": 200}


def test_a_hand_edited_models_key_cannot_break_a_turn(dial_files):
    """`core/agent/loop/run._role_chain` calls `model_chain` with no guard."""
    dial = dial_files({"models": "auto"})
    assert dial.model_chain("chat") == ()
    assert dial.model_chain("background") == ()
    assert dial.reader() == "auto"


def test_background_is_unset_by_default_and_never_borrows_the_chat_chain(dial_files):
    """An unset `background` reads empty rather than falling back to `chat`."""
    dial = dial_files({"models": {"chain": ["openai/gpt-4o"]}})
    assert dial.model_chain("background") == ()
    assert dial.model_chain("chat") == (("openai", "gpt-4o"),)
    assert dial_mod.Dial.ROLES == ("chat", "background", "reader", "utility", "summariser")


def test_a_set_background_chain_is_validated_exactly_like_the_chat_chain(dial_files):
    dial = dial_files({}, {"models": {
        "chain": ["openai/gpt-4o"],
        "background": ["ollama-local/qwen3.8", "ollama-local/qwen3.8", "not-a-model", "openai/gpt-4o"],
    }})
    assert dial.model_chain("background") == (("ollama-local", "qwen3.8"), ("openai", "gpt-4o")), 'a repeat was kept'


def test_a_hand_edited_background_value_reads_as_unset(dial_files):
    """`"models": {"background": "auto"}` is exactly the mistake `models.chain` already tolerates."""
    dial = dial_files({"models": {"chain": ["openai/gpt-4o"], "background": "auto"}})
    assert dial.model_chain("background") == ()
    assert dial.model_chain("chat") == (("openai", "gpt-4o"),)


def test_the_reader_is_one_value_and_auto_when_unset_or_not_text(dial_files):
    assert dial_files({"models": {"reader_class": " openai/gpt-4o-mini "}}).reader() == "openai/gpt-4o-mini"
    assert dial_files({"models": {"reader_class": ""}}).reader() == "auto"
    assert dial_files({"models": {"reader_class": ["chat"]}}).reader() == "auto"


def test_a_cap_of_zero_is_dropped_not_applied(dial_files):
    """A cap of zero is not a stricter cap."""
    dial = dial_files({"interactive_caps": {"max_tool_calls": 0, "max_wall_clock_s": 1800}})
    assert dial.interactive_caps() == {"max_wall_clock_s": 1800}


def test_a_memory_cap_of_zero_or_less_is_dropped_not_applied(dial_files):
    """The memory caps get the same floor as the interactive ones: `head_bytes: 0` would
    empty the memory head and a negative `facts_per_day` poisons downstream slicing, so
    both read as unset rather than being honoured."""
    dial = dial_files({"memory": {"caps": {"head_bytes": 0, "facts_per_day": -3,
                                           "lines_per_turn": 5}}})
    assert dial.memory_caps() == {"lines_per_turn": 5}


def test_every_memory_cap_the_defaults_name_can_be_tuned_from_the_overlay(dial_files):
    """The five curation-ask bounds are in `core.memory.domain.caps.DEFAULTS`, and a hand edit of one is read."""
    from core.memory.domain import caps as caps_mod

    asks = ("claim_chars", "id_chars", "quote_chars", "ask_tokens", "ask_secs")
    assert all(key in caps_mod.DEFAULTS for key in asks)
    dial = dial_files({"memory": {"caps": {key: 7 for key in asks}}})
    assert dial.memory_caps() == {key: 7 for key in asks}
    # every default is tunable, so a new default cannot be added without its overlay key
    assert set(dial_files({"memory": {"caps": {k: 7 for k in caps_mod.DEFAULTS}}}).memory_caps()) \
        == set(caps_mod.DEFAULTS)


def _routed(db, dial_files, **request_kwargs):
    """Route one request under a dial that raises the caps, and hand back the route."""
    import asyncio

    from core.agent.loop.run import RunRequest, execute_task

    dial_files({"interactive_caps": {"max_tool_calls": 80, "max_wall_clock_s": 1800},
                "models": {"chat": "ollama-local/qwen2.5:7b-instruct"}})
    outcome = asyncio.run(execute_task(
        db, RunRequest(text="compare these two options", dry_run=True, **request_kwargs)))
    return outcome.route


def test_a_person_waiting_gets_the_deeper_caps(db, dial_files):
    route = _routed(db, dial_files, interactive=True)
    assert route.caps.max_tool_calls == 80
    assert route.caps.max_wall_clock_s == 1800


def test_a_job_inherits_none_of_it(db, dial_files):
    """An unattended job may not spend the share reserved for you."""
    route = _routed(db, dial_files, job="curator")
    assert route.caps.max_tool_calls == 50, "a job picked up the interactive tool budget"
    assert route.caps.max_wall_clock_s == 600.0, "a job picked up the interactive clock"


def test_two_writes_inside_one_filesystem_tick_are_two_reads(dial_files, monkeypatch):
    """The dial keys its read of a file on mtime, inode and size, so an overlay replaced twice inside one tick."""
    import os

    from core.tools import overlay as overlay_mod

    dial_files({}, {"models": {"chain": ["openai/gpt-4o"]}})
    seen = os.stat(dial_mod.overlay_path())
    overlay_mod.atomic_write(dial_mod.overlay_path(), {"models": {"chain": ["ollama-local/qwen3.8"]}})
    os.utime(dial_mod.overlay_path(), ns=(seen.st_atime_ns, seen.st_mtime_ns))     # the tick has not moved
    assert dial_mod.current().model_chain("chat") == (("ollama-local", "qwen3.8"),)
