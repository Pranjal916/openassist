"""The cap on PERSONA.md is the owner's to set in config, and a bad value names its key."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent.context import persona as persona_mod
from tests.doubles import fresh_db
from core.security import rails
from tests.doubles import write_note

SHIPPED = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _policy_with(tmp_path, monkeypatch, **agent) -> None:
    doc = json.loads(json.dumps(SHIPPED))
    doc["agent"].pop("persona_bytes", None)
    doc["agent"].update(agent)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    rails.forget()


LONG = "\n".join("x" * 40 for _ in range(100))


def test_persona_cap_comes_from_policy(db, tmp_path, monkeypatch):
    _policy_with(tmp_path, monkeypatch, persona_bytes=200)
    write_note("PERSONA.md", LONG)
    note = persona_mod.persona_note()
    kept = note.rsplit("\n", 1)[0]
    assert persona_mod.persona_bytes() == 200
    assert 0 < len(kept.encode()) <= 200, f"the note kept {len(kept.encode())} bytes under a 200 cap"
    assert "first 200 bytes" in note


def test_the_shipped_policy_sets_the_cap(db):
    assert SHIPPED["agent"]["persona_bytes"] == persona_mod.persona_bytes() == 1500


@pytest.mark.parametrize("bad", [True, 1.5, "200", 0, -5, None])
def test_invalid_persona_cap_names_the_key(db, tmp_path, monkeypatch, bad):
    _policy_with(tmp_path, monkeypatch, persona_bytes=bad)
    with pytest.raises(rails.PolicyKeyError, match=r"agent\.persona_bytes"):
        persona_mod.persona_bytes()


def test_a_policy_older_than_the_key_starts_on_the_documented_default(db, tmp_path, monkeypatch):
    _policy_with(tmp_path, monkeypatch)
    assert persona_mod.persona_bytes() == persona_mod.DEFAULT_PERSONA_BYTES == 1500
    write_note("PERSONA.md", LONG)
    assert "first 1500 bytes" in persona_mod.persona_note()


def test_the_cap_is_checked_when_the_module_loads_so_a_bad_value_stops_the_start(
        tmp_path, monkeypatch):
    """A bad value must not wait for a first turn to be found: importing the module reads it."""
    _policy_with(tmp_path, monkeypatch, persona_bytes=0)
    import importlib
    import sys
    saved = sys.modules.pop("core.agent.context.persona")
    try:
        with pytest.raises(rails.PolicyKeyError, match=r"agent\.persona_bytes"):
            importlib.import_module("core.agent.context.persona")
    finally:
        sys.modules["core.agent.context.persona"] = saved
