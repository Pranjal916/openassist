"""The recipes copied from another project are pinned, mirrored for the gateway, and off."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agent import skill_ops
from core.security import rails
from core.skills import bundled as bundled_mod
from core.skills import registry as skills_mod
from tests.doubles import fresh_db

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "core" / "skills" / "bundled"
RECIPES = sorted(p.name for p in SHIPPED.iterdir() if p.is_dir() and p.name not in {"curate", "analyst"})


@pytest.fixture()
def conn(tmp_path):
    c = fresh_db(tmp_path / "s.db")
    return c


def _policy(tmp_path, monkeypatch, entries):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"skills": entries}))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "no-overlay.json"))
    rails.forget()


def _shipped_pins():
    return json.loads((ROOT / "config" / "policy.json").read_text())["skills"]


def test_the_recipes_exist():
    assert {"llm-wiki", "email-inbox-triage", "weekly-review-planning"} <= set(RECIPES)


@pytest.mark.parametrize("name", RECIPES)
def test_a_recipe_is_pinned_in_the_policy(name):
    sha = skills_mod.bundle_sha256(SHIPPED / name)
    want = f"{name}{bundled_mod.PIN_SEPARATOR}{sha}"
    assert want in _shipped_pins(), f"policy.json does not pin {name} at {sha}"
    assert bundled_mod.read(name).sha256 == sha


@pytest.mark.parametrize("name", RECIPES)
def test_a_recipe_says_where_it_came_from_and_is_off(name):
    found = bundled_mod.read(name)
    assert found.default_on is False
    assert "source: Hermes Agent @ " in found.text.split("\n---\n", 1)[0]
    assert found.tools is None, "a copied recipe must not narrow a turn it was never measured on"


def test_no_shipped_policy_entry_switches_a_copied_recipe_on():
    rails.forget()
    assert [e for e in _shipped_pins() if "@" not in e] == []
    for name in RECIPES:
        assert rails.grants_skill(name) is False


@pytest.mark.parametrize("name", RECIPES)
def test_off_by_default_hides_the_recipe_and_refuses_the_load(conn, name, tmp_path, monkeypatch):
    rails.forget()
    granted, _ = skills_mod.granted_for_run(conn, "memory")
    assert name not in [g.name for g in granted], "an off recipe was offered to the run"
    out = skill_ops.load_skill(None, "memory", {"name": name})
    assert "off on this machine" in out and "---" not in out, out
    # control: the same machine with the recipe named plainly serves its pinned text
    entries = _shipped_pins() + [name]
    _policy(tmp_path, monkeypatch, entries)
    served = skill_ops.load_skill(None, "memory", {"name": name})
    assert served == bundled_mod.read(name).text
    granted, _ = skills_mod.granted_for_run(conn, "memory")
    assert (name, "bundled") in [(g.name, g.source) for g in granted]


def test_curation_stays_on_with_no_plain_name():
    rails.forget()
    assert bundled_mod.is_on(bundled_mod.read("curate"))
