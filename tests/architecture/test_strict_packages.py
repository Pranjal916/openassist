"""The stricter rules reach exactly the packages on the list, and the list only grows."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

from tests.architecture.strict_packages import PYTHON_GLOBS, ROOT, load, mypy_modules, typed_paths

CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SCOPED_RULES = {"UP", "B", "C90", "N", "SIM"}
STRICT_FLAGS = {
    "disallow_any_generics", "disallow_subclassing_any", "disallow_untyped_calls",
    "disallow_untyped_defs", "disallow_incomplete_defs", "check_untyped_defs",
    "disallow_untyped_decorators", "warn_unused_ignores", "warn_return_any",
    "no_implicit_reexport", "strict_equality", "extra_checks",
}
APP_FLAGS = STRICT_FLAGS - {"disallow_any_generics", "warn_return_any"}


def test_the_list_only_grows():
    now, floor = load("strict_packages.json"), load("strict_packages.floor.json")
    dropped = {lang: sorted(set(floor[lang]) - set(now.get(lang, []))) for lang in floor}
    assert not any(dropped.values()), f"entries fell below the floor: {dropped}"


def test_every_entry_exists_on_disk():
    """A listed path that names nothing passes every check vacuously: the entry goes with its package."""
    missing = sorted(
        {entry for name in ("strict_packages.json", "strict_packages.floor.json")
         for entries in load(name).values() for entry in entries
         if not (ROOT / entry.removesuffix("/**")).exists()})
    assert not missing, f"entries that name no path on disk: {missing}"


def test_ruff_scopes_its_extra_rules_to_the_list():
    lint = CONFIG["tool"]["ruff"]["lint"]
    ignores = lint["per-file-ignores"]
    key = "!{" + ",".join(PYTHON_GLOBS) + "}"
    assert set(ignores.get(key, [])) == SCOPED_RULES, f"per-file-ignores needs the key {key!r}"
    assert SCOPED_RULES | {"F", "E9", "E722"} == set(lint["select"])
    assert CONFIG["tool"]["ruff"]["lint"]["mccabe"]["max-complexity"] == 10


def test_mypy_overrides_are_the_list_in_two_tiers():
    strict, relaxed = mypy_modules()
    seen = {}
    for block in CONFIG["tool"]["mypy"]["overrides"]:
        flags = {name for name, on in block.items() if on is True}
        seen[frozenset(flags)] = sorted(block["module"])
    assert seen == {frozenset(STRICT_FLAGS): sorted(strict), frozenset(APP_FLAGS): sorted(relaxed)}
    top = CONFIG["tool"]["mypy"]
    assert top["follow_imports"] == "silent" and top["warn_redundant_casts"] is True


def _mypy(cwd: Path, *targets: Path) -> str:
    out = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", str(ROOT / "pyproject.toml"),
         "--cache-dir", str(cwd / ".mypy_cache"), *map(str, targets)],
        cwd=cwd, capture_output=True, text=True, timeout=300)
    return out.stdout + out.stderr


def test_listed_packages_that_exist_pass_mypy():
    paths = typed_paths()
    if paths:
        output = _mypy(ROOT, *paths)
        assert "error" not in output, output


def test_mypy_bites_in_each_tier_and_nowhere_else(tmp_path):
    """The same untyped def is an error in domain, ports and app; a bare `list` only in domain and ports; neither in adapters."""
    bare, untyped = "def f(x: list) -> int:\n    return len(x)\n", "def g(x):\n    return x\n"
    files = {
        "core/spaces/domain/m.py": bare + untyped, "core/spaces/ports.py": bare,
        "core/spaces/app/m.py": bare + untyped, "core/spaces/adapters/m.py": bare + untyped,
    }
    for name, body in files.items():
        for parent in Path(name).parents[:-1]:  # the last one is "." itself
            (tmp_path / parent).mkdir(parents=True, exist_ok=True)
            (tmp_path / parent / "__init__.py").touch()
        (tmp_path / name).write_text(body, encoding="utf-8")
    errors = {line.split(": error")[0] for line in _mypy(tmp_path, tmp_path / "core").splitlines()
              if ": error" in line}
    assert errors == {
        "core/spaces/domain/m.py:1", "core/spaces/domain/m.py:3", "core/spaces/ports.py:1",
        "core/spaces/app/m.py:3",
    }
