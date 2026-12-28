"""`models.utility` is a role the owner points at any model they enrolled, like the background chain: not a place."""

from __future__ import annotations

import pytest

from core.agent import toolbox as tools_mod
from core.config import routing as dial_mod
from core.inference import modelcache
from core.inference import resolve as resolve_mod
from core.settings import selfmanage as sm
from core.settings import store as settings_mod
from core.tools import overlay as overlay_mod
from core.types import FailedAnswer
from tests.doubles import fresh_db

PICK = "ollama-local/qwen3.8"
CLOUD = "anthropic/claude-opus-5"
DEFAULT = "ollama-local/qwen2.5:7b-instruct"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    modelcache.remember("ollama-local", ["qwen3.8", "qwen2.5:7b-instruct"])
    from core.inference import chosen as chosen_mod
    chosen_mod.mirror([{"slug": "ollama-local", "model": m} for m in modelcache.models_for("ollama-local")])     # the owner chose them all
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _utility() -> tuple:
    return dial_mod.current().model_chain("utility")


@pytest.mark.parametrize("value,expected", [(PICK, (("ollama-local", "qwen3.8"),)), (CLOUD, (("anthropic", "claude-opus-5"),))])
def test_the_owner_can_name_any_model_and_the_dial_reads_it(conn, value, expected):
    overlay_mod.write_key("routing", "utility", value, nest="models")

    assert _utility() == expected


def test_a_stray_string_reads_as_unset_and_unset_runs_on_the_machine_s_own_model(conn):
    overlay_mod.write_key("routing", "utility", "no-slash", nest="models")

    assert _utility() == ()
    assert resolve_mod.resolve("utility").members == (("ollama-local", "qwen2.5:7b-instruct"),)


def test_the_assistant_s_tool_refuses_utility_and_writes_nothing(conn):
    answered = tools_mod._set_setting(conn, {"key": "models.utility", "value": PICK})

    assert isinstance(answered, FailedAnswer) and answered.reason == "not_run"
    assert "user's to choose" in answered
    assert _utility() == ()


def test_the_assistant_is_told_the_lever_cannot_be_changed(conn):
    row = {r["key"]: r for r in sm.read_settings(conn)}["models.utility"]
    assert row["changeable"] is False

    listed = tools_mod._get_settings(conn, {"group": "models"})
    line = next(ln for ln in listed.splitlines() if ln.startswith("models.utility"))
    assert "you cannot change this one" in line


def test_the_owner_s_own_write_lands_and_is_put_back_to_the_default(conn):
    assert settings_mod.set_value(conn, "models.utility", PICK, source="owner") == PICK
    assert _utility() == (("ollama-local", "qwen3.8"),)

    assert settings_mod.clear(conn, "models.utility") is True

    assert _utility() == ()
    assert settings_mod.get(conn, "models.utility") == DEFAULT


def test_an_agent_cannot_move_the_summariser_either():
    """Which model reads a whole conversation back is the owner's to choose, in Settings → Models, as the utility model's is."""
    assert "models.summariser" in sm.DENIED
    assert "models.summariser" in sm._DENIED_BECAUSE and "user's to choose" in sm._DENIED_BECAUSE["models.summariser"]
