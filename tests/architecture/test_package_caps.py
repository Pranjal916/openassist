"""The feature packages on `strict_packages.json` stay small and stateless, read straight from the
ast.
"""

from __future__ import annotations

import ast

from tests.architecture.strict_packages import ROOT, python_files

MAX_LINES = 400
MUTABLE_LITERALS = (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
MUTABLE_CALLS = {"list", "dict", "set", "bytearray", "defaultdict", "deque", "Counter", "OrderedDict"}


def _mutable(node: ast.stmt) -> bool:
    if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
        return False
    value = node.value
    if isinstance(value, ast.Call):
        return getattr(value.func, "id", getattr(value.func, "attr", None)) in MUTABLE_CALLS
    return isinstance(value, MUTABLE_LITERALS) and "__all__" not in ast.unparse(node)


def _depth(name: str, bases: dict[str, list[str]]) -> int:
    return max((1 + _depth(b, bases) for b in bases.get(name, []) if b in bases), default=0)


def violations(files: dict[str, str]) -> list[str]:
    """Every cap broken by `files` (path -> source), one message each."""
    trees = {path: ast.parse(source) for path, source in files.items()}
    bases = {
        n.name: [b.id for b in n.bases if isinstance(b, ast.Name)]
        for tree in trees.values() for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
    }
    found = []
    for path, tree in trees.items():
        if len(files[path].splitlines()) > MAX_LINES:
            found.append(f"{path} is over {MAX_LINES} lines")
        found += [f"{path}:{n.lineno} module-level mutable state" for n in tree.body if _mutable(n)]
        for n in ast.walk(tree):
            if isinstance(n, ast.Global):
                found.append(f"{path}:{n.lineno} global statement")
            elif isinstance(n, ast.ClassDef) and _depth(n.name, bases) > 1:
                found.append(f"{path}:{n.lineno} {n.name} inherits two project classes deep")
    return found


def test_listed_packages_keep_to_the_caps():
    found = violations({str(p.relative_to(ROOT)): p.read_text(encoding="utf-8") for p in python_files()})
    assert not found, "\n".join(found)


def test_the_caps_bite():
    sources = {
        "big.py": "x = 1\n" * 401,
        "state.py": "CACHE: dict[str, int] = {}\nNAMES = ('a',)\n__all__ = ['x']\ndef f():\n    global CACHE\n",
        "tree.py": "class A: ...\nclass B(A): ...\nclass C(B): ...\nclass E(Exception): ...\n",
    }
    assert violations(sources) == [
        "big.py is over 400 lines", "state.py:1 module-level mutable state",
        "state.py:5 global statement", "tree.py:3 C inherits two project classes deep",
    ]
