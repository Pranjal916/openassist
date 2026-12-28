"""Every package under `core/` and `hostd/` declares its surface, and nothing reaches past it."""

from __future__ import annotations

import ast
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("core", "hostd")
DOCSTRING_LIMIT = 10
README_LIMIT = 60


@dataclass(frozen=True)
class Package:
    dotted: str
    dir: Path
    init_path: Path


def _discover_packages() -> dict[str, Package]:
    """Every directory under `core/` or `hostd/` that has an `__init__.py`, keyed by its dotted name (`core.memory.domain`, not a file path)."""
    found: dict[str, Package] = {}
    for base in SCAN_ROOTS:
        base_dir = ROOT / base
        if not base_dir.is_dir():
            continue
        for init_path in base_dir.rglob("__init__.py"):
            pkg_dir = init_path.parent
            dotted = ".".join(pkg_dir.relative_to(ROOT).parts)
            found[dotted] = Package(dotted=dotted, dir=pkg_dir, init_path=init_path)
    return found


PACKAGES = _discover_packages()


def _is_top_level(dotted: str) -> bool:
    """A direct child of `core` or `hostd` — exactly one dot for `core.X`, none for `hostd`."""
    if dotted == "hostd":
        return True
    parts = dotted.split(".")
    return len(parts) == 2 and parts[0] == "core"


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _docstring_span(tree: ast.Module) -> tuple[str | None, int]:
    """The module docstring, and how many physical lines it spans (0 if there is none)."""
    if not tree.body:
        return None, 0
    first = tree.body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        doc = first.value.value
        span = (first.end_lineno or first.lineno) - first.lineno + 1
        return doc, span
    return None, 0


def _bound_names(tree: ast.Module) -> set[str]:
    """Every name `__init__.py` itself binds: assignments, imports, defs."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
    return names


def _all_list(tree: ast.Module) -> list[str] | None:
    """The literal strings assigned to `__all__` at module level, or `None` if there is no such assignment, or `"NOT_A_LIST"` sentinel-free."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
        ):
            if isinstance(node.value, (ast.List, ast.Tuple)):
                return [
                    elt.value
                    for elt in node.value.elts
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                ]
            return []  # __all__ exists but is not a literal list/tuple — treat as empty
    return None


def _submodule_names(pkg_dir: Path) -> set[str]:
    """Direct children of `pkg_dir` that are themselves a module (`name.py`) or a subpackage (`name/__init__.py`)."""
    names: set[str] = set()
    for child in pkg_dir.iterdir():
        if child.is_file() and child.suffix == ".py" and child.name != "__init__.py":
            names.add(child.stem)
        elif child.is_dir() and (child / "__init__.py").is_file():
            names.add(child.name)
    return names


# ------------------------------------------------------------------ (a) + (b): the facade ----


def test_every_package_has_a_short_docstring_and_an_all():
    """(a) A docstring of ten lines or fewer, and an `__all__` — measured, not assumed."""
    failures = []
    for dotted, pkg in sorted(PACKAGES.items()):
        tree = _parse(pkg.init_path)
        doc, span = _docstring_span(tree)
        if doc is None:
            failures.append(f"{dotted}/__init__.py has no module docstring")
        elif span > DOCSTRING_LIMIT:
            failures.append(
                f"{dotted}/__init__.py's docstring spans {span} lines, over the "
                f"{DOCSTRING_LIMIT}-line limit"
            )
        if _all_list(tree) is None:
            failures.append(f"{dotted}/__init__.py has no __all__")
    assert not failures, "\n".join(failures)


def test_every_all_entry_resolves_to_something_real():
    """(b) A name in `__all__` that resolves to nothing is a published surface that does not exist — caught here instead of at the caller's `ImportError`."""
    failures = []
    for dotted, pkg in sorted(PACKAGES.items()):
        tree = _parse(pkg.init_path)
        names = _all_list(tree)
        if not names:
            continue
        bound = _bound_names(tree)
        submodules = _submodule_names(pkg.dir)
        for name in names:
            if name not in bound and name not in submodules:
                failures.append(
                    f"{dotted}.__all__ lists {name!r}, which is neither a name bound in "
                    f"{dotted}/__init__.py nor a submodule/subpackage beside it"
                )
    assert not failures, "\n".join(failures)


# ------------------------------------------------------------------------- (c): the README ----


def test_every_top_level_package_has_a_short_readme():
    """(c) A README beside every top-level package, sixty lines or fewer."""
    failures = []
    for dotted, pkg in sorted(PACKAGES.items()):
        if not _is_top_level(dotted):
            continue
        readme = pkg.dir / "README.md"
        if not readme.is_file():
            failures.append(f"{dotted}/ has no README.md")
            continue
        lines = sum(1 for _ in readme.open(encoding="utf-8"))
        if lines > README_LIMIT:
            failures.append(
                f"{dotted}/README.md is {lines} lines, over the {README_LIMIT}-line limit"
            )
    assert not failures, "\n".join(failures)


# --------------------------------------------------------------------- (d): no reaching in ----


def _longest_known_ancestor(dotted: str) -> str | None:
    """The longest package in `PACKAGES` that is a proper prefix of `dotted`."""
    parts = dotted.split(".")
    for end in range(len(parts) - 1, 0, -1):
        candidate = ".".join(parts[:end])
        if candidate in PACKAGES:
            return candidate
    return None


def _owning_package(pyfile: Path) -> str:
    """The dotted package a file belongs to — its own directory, not itself."""
    return ".".join(pyfile.parent.relative_to(ROOT).parts)


def _resolve_relative(module: str | None, level: int, importer_pkg: str) -> str | None:
    """A relative import's absolute dotted module, Python's own rule: `level=1` is the importer's own package, each extra level strips one more component."""
    anchor_parts = importer_pkg.split(".")
    # Climb level-1 extra steps beyond the package itself.
    climb = level - 1
    if climb > 0:
        if climb >= len(anchor_parts):
            return None
        anchor_parts = anchor_parts[: len(anchor_parts) - climb]
    anchor = ".".join(anchor_parts)
    return f"{anchor}.{module}" if module else anchor


def _is_real(dotted: str) -> bool:
    rel = Path(*dotted.split("."))
    return (ROOT / rel).with_suffix(".py").is_file() or (ROOT / rel / "__init__.py").is_file()


def _reached_dotted_paths(tree: ast.Module, importer_pkg: str) -> set[str]:
    """Every dotted path this file's imports actually reach on disk."""
    reached: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in SCAN_ROOTS and _is_real(alias.name):
                    reached.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                base = _resolve_relative(node.module, node.level, importer_pkg)
                if base is None:
                    continue
            elif node.module and node.module.split(".")[0] in SCAN_ROOTS:
                base = node.module
            else:
                continue
            for alias in node.names:
                candidate = f"{base}.{alias.name}"
                reached.add(candidate if _is_real(candidate) else base)
    return reached


def _watched_files() -> list[Path]:
    files = []
    for base in SCAN_ROOTS:
        base_dir = ROOT / base
        if base_dir.is_dir():
            files.extend(sorted(base_dir.rglob("*.py")))
    return files


def test_nothing_reaches_past_a_packages_declared_surface():
    """(d) `core.Y.<module>` from outside `Y` must be a module `Y.__all__` actually lists, never an underscore-prefixed one."""
    package_all: dict[str, list[str]] = {}
    for dotted, pkg in PACKAGES.items():
        names = _all_list(_parse(pkg.init_path))
        package_all[dotted] = names or []

    failures = []
    for pyfile in _watched_files():
        if pyfile.name == "__init__.py":
            importer_pkg = ".".join(pyfile.parent.relative_to(ROOT).parts)
        else:
            importer_pkg = _owning_package(pyfile)
        tree = _parse(pyfile)
        for dotted in sorted(_reached_dotted_paths(tree, importer_pkg)):
            ancestor = _longest_known_ancestor(dotted)
            if ancestor is None:
                continue  # `dotted` IS a package itself, or names no package at all
            module_name = dotted[len(ancestor) + 1 :].split(".")[0]
            if ancestor == importer_pkg or importer_pkg.startswith(ancestor + "."):
                continue  # own package, or a sub-package reaching the package it sits inside
            allowed = package_all.get(ancestor, [])
            if module_name.startswith("_"):
                failures.append(
                    f"{pyfile.relative_to(ROOT)} imports {ancestor}.{module_name}, "
                    f"an underscore-prefixed module of {ancestor}"
                )
            elif module_name not in allowed:
                failures.append(
                    f"{pyfile.relative_to(ROOT)} imports {ancestor}.{module_name}, which "
                    f"{ancestor}.__all__ does not list"
                )
    assert not failures, "\n".join(failures)


def test_every_core_memory_module_survives_being_the_first_import():
    memory_dir = ROOT / "core" / "memory"
    modules = sorted(
        ".".join(p.relative_to(ROOT).with_suffix("").parts) for p in memory_dir.rglob("*.py")
        if p.name != "__init__.py")
    assert len(modules) >= 20, "the module list looks too short to be a real scan"
    failures = []
    for dotted in modules:
        result = subprocess.run(
            [sys.executable, "-c", f"import {dotted}"],
            cwd=ROOT, capture_output=True, text=True, timeout=300)  # a hang guard: a loaded machine takes 30s to start one
        if result.returncode != 0:
            failures.append(f"{dotted}: {(result.stderr.strip().splitlines() or [''])[-1]}")
    assert not failures, "\n".join(failures)
