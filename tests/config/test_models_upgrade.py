"""An overlay an older build wrote reads as today's four roles, so nothing the owner set is lost."""

from __future__ import annotations

import json

import pytest

from core.config import roles as roles_mod
from core.config import routing as dial_mod
from core.settings import store as settings_mod
from core.tools import overlay as overlay_mod
from tests.doubles import fresh_db

CHAIN = ["anthropic/claude-opus-5", "openai/gpt-4o"]
ON_THIS_MACHINE, FOLLOWS_CHAT = roles_mod.ON_THIS_MACHINE, roles_mod.FOLLOWS_CHAT


def _old(**models) -> dict:
    return {"models": {"chain": CHAIN, **models}, "interactive_caps": {"max_tool_calls": 9}}


def test_a_local_light_chain_is_the_background_chain_and_the_rest_of_the_file_is_untouched():
    got = dial_mod.upgraded(_old(light=["ollama-local/qwen3.8"], reader_class="local"))
    assert got["models"] == {"chain": CHAIN, "background": ["ollama-local/qwen3.8"], "reader_class": "local"}
    assert got["interactive_caps"] == {"max_tool_calls": 9}


LOCAL_LIGHT = ["ollama-local/qwen3.8", "ollama-local/llama3:8b"]
CLOUD_LIGHT = ["openai/gpt-4o-mini"]


@pytest.mark.parametrize("job_class, light, background", [
    # `local` keeps memory jobs at home: a cloud `light` chain must never take over what the owner kept on this machine.
    ("local", CLOUD_LIGHT, [ON_THIS_MACHINE]),
    ("local", LOCAL_LIGHT, [ON_THIS_MACHINE]),
    ("local", None, [ON_THIS_MACHINE]),
    # `chat` follows the chat chain as it stands, not a copy taken now.
    ("chat", None, [FOLLOWS_CHAT]),
    ("chat", CLOUD_LIGHT, [FOLLOWS_CHAT]),
    # `auto` and unset: the jobs ran on this machine's model while it fit. A light chain carries over only when it is entirely on this machine.
    ("auto", LOCAL_LIGHT, LOCAL_LIGHT),
    (None, LOCAL_LIGHT, LOCAL_LIGHT),
    ("auto", None, None),
    (None, None, None),
])
def test_job_class_folds_into_background_with_containment_first(job_class, light, background):
    models = {k: v for k, v in (("job_class", job_class), ("light", light)) if v is not None}
    got = dial_mod.upgraded(_old(**models))["models"]
    assert got.get("background") == background
    assert "light" not in got and "job_class" not in got


@pytest.mark.parametrize("job_class", ["auto", None])
@pytest.mark.parametrize("light", [CLOUD_LIGHT, ["ollama-local/qwen3.8", "openai/gpt-4o-mini"], ["anthropic/claude-haiku-4-5"]])
def test_a_light_chain_naming_a_cloud_model_never_takes_over_what_the_memory_jobs_read_with(job_class, light):
    """It was chosen for light tasks, not for reading the owner's notes and chats."""
    models = {"light": light, **({"job_class": job_class} if job_class else {})}
    got = dial_mod.upgraded(_old(**models))["models"]
    assert "background" not in got and "light" not in got


def test_a_background_the_owner_already_set_wins():
    got = dial_mod.upgraded(_old(light=["a/b"], job_class="chat", background=["ollama-local/qwen3.8"]))["models"]
    assert got["background"] == ["ollama-local/qwen3.8"]


def test_a_current_or_hand_broken_file_is_returned_as_it_is():
    current = {"models": {"chain": CHAIN, "background": ["a/b"]}}
    assert dial_mod.upgraded(current) is current
    for broken in ({}, {"models": "auto"}, {"models": None}):
        assert dial_mod.upgraded(broken) is broken


def test_every_reader_of_the_file_sees_the_upgraded_view(tmp_path, monkeypatch):
    path = tmp_path / "routing.json"
    path.write_text(json.dumps(_old(light=["ollama-local/qwen3.8"], job_class="auto")))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(path))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    assert dial_mod.current().model_chain("background") == (("ollama-local", "qwen3.8"),)
    assert overlay_mod.read("routing")["models"]["background"] == ["ollama-local/qwen3.8"]
    conn = fresh_db(tmp_path / "t.db")
    held = {r["key"]: r for r in settings_mod.describe(conn)["settings"]}
    assert held["models.background"]["value"] == ["ollama-local/qwen3.8"] and held["models.background"]["source"] == "set"
    assert "models.light" not in held and "models.job_class" not in held
    conn.close()


def test_the_next_write_replaces_the_old_keys(tmp_path, monkeypatch):
    path = tmp_path / "routing.json"
    path.write_text(json.dumps(_old(light=["ollama-local/qwen3.8"], job_class="local")))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(path))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    overlay_mod.write_key("routing", "chain", ["openai/gpt-4o"], nest="models")
    on_disk = json.loads(path.read_text())["models"]
    assert "light" not in on_disk and "job_class" not in on_disk and on_disk["chain"] == ["openai/gpt-4o"]
