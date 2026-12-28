"""`core/memory/app/policy.py` is the only reader of the memory namespace policy."""

from __future__ import annotations

import ast

import pytest

from tests.architecture.strict_packages import ROOT

READER = ROOT / "core" / "memory" / "app" / "policy.py"
#: The plugin specs' directory is `<policy dir>/workloads`: runtime data that shares the word with the shipped
#: config folder and holds no memory policy.
SPEC_STORE = ROOT / "core" / "plugins" / "adapters" / "specs.py"
#: Where product code lives; tests and docs may name the file.
CODE = ("core", "hostd", "deploy", "tools")
#: What only the reader says: the folder the policy file is shipped in.
MARKS = ("workloads",)


def _strings(source: str) -> list[tuple[int, str]]:
    return [(n.lineno, n.value) for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def readers(files: dict[str, str]) -> list[str]:
    """Every file (path -> source) whose code names the policy file's folder, alone or inside a longer string."""
    return sorted(f"{path}:{line}" for path, source in files.items()
                  for line, value in _strings(source) if any(mark in value for mark in MARKS))


def test_only_the_policy_module_reads_the_policy_file():
    files = {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
             for top in CODE if (ROOT / top).is_dir() for p in (ROOT / top).rglob("*.py")
             if p not in (READER, SPEC_STORE) and ".venv" not in p.parts}
    assert readers(files) == []
    assert readers({str(READER.relative_to(ROOT)): READER.read_text(encoding="utf-8")}), (
        "the sweep no longer finds the one reader")


def test_the_sweep_bites():
    assert readers({"a.py": 'open(root / "workloads" / "memory.json")', "b.py": "x = 1"}) == ["a.py:1"]


@pytest.mark.parametrize("source", [
    'open("config/workloads/memory.json")', 'open(f"{root}/config/workloads/{name}")',
    'Path("workloads/memory.json")'])
def test_the_sweep_finds_the_folder_named_inside_a_longer_string(source):
    assert readers({"a.py": source}) == ["a.py:1"]
