"""The chat chain is the model the owner picked unless the owner adds more."""

from __future__ import annotations

import json

import pytest

from core.config import routing as dial_mod
from core.inference import resolve as resolve_mod
from core.settings import store as settings_mod
from tests.doubles import fresh_db

HAIKU, QWEN = "custom/claude-haiku-4-5", "ollama-local/qwen2.5:7b"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    overlay = tmp_path / "routing-overlay.json"
    overlay.write_text(json.dumps({"models": {"chain": [HAIKU, QWEN]}}))
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(overlay))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    from core.inference import modelcache

    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: {"custom": ("claude-haiku-4-5",), "ollama-local": ("qwen2.5:7b",)}.get(slug, ()))
    db = fresh_db(tmp_path / "t.db")
    yield db, overlay
    db.close()


def test_a_chain_the_owner_writes_is_kept_as_written(conn):
    db, overlay = conn
    assert resolve_mod.resolve("chat").members == (("custom", "claude-haiku-4-5"),), "an install from before: the backup waits"

    settings_mod.set_value(db, "models.chain", [HAIKU, QWEN])
    dial_mod._read.cache_clear()

    assert json.loads(overlay.read_text())["models"]["chain_kept"] == [HAIKU, QWEN]
    assert resolve_mod.resolve("chat").members == (("custom", "claude-haiku-4-5"), ("ollama-local", "qwen2.5:7b"))


def _dial(chain, kept=None):
    models = {"chain": chain}
    if kept is not None:
        models["chain_kept"] = kept
    return dial_mod.Dial({"models": models})


def test_a_backup_nobody_kept_does_not_answer_and_the_chain_says_so():
    """An unkept backup is held back, and the chain's reason names it."""
    got = resolve_mod.resolve("chat", dial=_dial([HAIKU, QWEN]))
    assert got.members == (("custom", "claude-haiku-4-5"),)
    assert got.held_back == (("ollama-local", "qwen2.5:7b"),)
    assert "qwen2.5:7b" in got.why and "keep" in got.why


def test_a_kept_record_for_another_chain_keeps_nothing():
    """A kept record for a different order does not keep this chain."""
    got = resolve_mod.resolve("chat", dial=_dial([HAIKU, QWEN], kept=[QWEN, HAIKU]))
    assert got.members == (("custom", "claude-haiku-4-5"),)
