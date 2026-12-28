"""Every first-party import in `deploy/`, including the ones inside a script string, names a module that exists.

The journey runs most of its probes as `python -c <string>` inside a container, so an import there is invisible to ruff,
mypy and import-linter: a moved module (`core.rooms.domain.layout` became `core.workload.layout`) breaks the step only
when the journey runs on a live stack. This walk reads each `deploy/*.py` file's own imports and every string constant
in it, finds each line that is a whole `import core...` / `from core... import ...` statement, and resolves it here.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILES = sorted((ROOT / "deploy").glob("*.py"))
FIRST_PARTY = ("core", "hostd")
_FROM = re.compile(r"^from ((?:core|hostd)(?:\.\w+)*) import \(?([\w, ]+?)\)?$")
_IMPORT = re.compile(r"^import ((?:core|hostd)(?:\.\w+)*)(?: as \w+)?$")


def _statements(text: str) -> list[tuple[str, list[str]]]:
    """`(module, names)` for each line of `text` that is a whole first-party import statement."""
    found = []
    for line in re.split(r"[\n;]", text):
        line = line.strip()
        if m := _FROM.match(line):
            found.append((m.group(1), [n.strip().split(" as ")[0] for n in m.group(2).split(",") if n.strip()]))
        elif m := _IMPORT.match(line):
            found.append((m.group(1), []))
    return found


def imports_in(source: str) -> list[tuple[int, str, list[str]]]:
    """`(line, module, names)` for the file's own first-party imports and those inside its string constants."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in FIRST_PARTY and not node.level:
            found.append((node.lineno, node.module, [a.name for a in node.names]))
        elif isinstance(node, ast.Import):
            found += [(node.lineno, a.name, []) for a in node.names if a.name.split(".")[0] in FIRST_PARTY]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found += [(node.lineno, module, names) for module, names in _statements(node.value)]
    return found


def unresolved(module: str, names: list[str]) -> list[str]:
    """What of `from module import names` (or `import module`) does not exist in this tree."""
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        spec = None
    if spec is None:
        return [module]
    is_package = spec.submodule_search_locations is not None
    missing = [n for n in names if not is_package or importlib.util.find_spec(f"{module}.{n}") is None]
    if missing:
        loaded = importlib.import_module(module)
        missing = [n for n in missing if not hasattr(loaded, n)]
    return [f"{module}.{n}" for n in missing]


def test_the_walk_reads_script_strings_and_ignores_prose():
    source = ('S = (\n    "import json\\n"\n    "from core.workload import layout\\n"\n)\n'
              'T = "from core.rooms.bridge.adapters.client import Bridge; Bridge().ping()"\n'
              'U = "a sentence that says from core.x import y in passing."\n')
    assert [(m, n) for _, m, n in imports_in(source)] == [
        ("core.workload", ["layout"]), ("core.rooms.bridge.adapters.client", ["Bridge"])]
    assert unresolved("core.rooms.domain", ["layout"]) == ["core.rooms.domain.layout"]
    assert unresolved("core.memoryapi", []) == ["core.memoryapi"]
    assert unresolved("core.workload", ["layout"]) == []


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_every_first_party_import_in_a_deploy_script_resolves(path):
    broken = [f"{path.relative_to(ROOT)}:{line} {name}"
              for line, module, names in imports_in(path.read_text(encoding="utf-8"))
              for name in unresolved(module, names)]
    assert not broken, "these imports name a module or attribute that is not in the tree:\n" + "\n".join(broken)
