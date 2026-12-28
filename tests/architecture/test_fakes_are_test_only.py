"""No file under `core/` or `hostd/` imports anything from `tests`."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("core", "hostd")


def _imports_tests(tree: ast.Module) -> bool:
    """True when `tree` imports `tests` or any `tests.*` submodule at module level."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name == "tests" or alias.name.startswith("tests.")
                  for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module and (node.module == "tests" or node.module.startswith("tests.")):
                return True
    return False


def test_the_checker_catches_a_synthetic_import_of_tests():
    """The negative control: a file that imports a test-only fake, fed as a string rather than written into the real tree."""
    caught = _imports_tests(ast.parse("from tests.memory.fakes import FakeMemoryService\n"))
    clean = _imports_tests(ast.parse("from core.memory.factory import service as memory_service\n"))
    assert caught and not clean


def test_no_core_or_hostd_file_imports_tests():
    failures = []
    for base in SCAN_ROOTS:
        base_dir = ROOT / base
        if not base_dir.is_dir():
            continue
        for pyfile in sorted(base_dir.rglob("*.py")):
            tree = ast.parse(pyfile.read_text(encoding="utf-8"), filename=str(pyfile))
            if _imports_tests(tree):
                failures.append(str(pyfile.relative_to(ROOT)))
    assert not failures, (
        "a production file imports from tests/ — a fake must stay structurally impossible "
        f"to reach from core/ or hostd/: {failures}"
    )
