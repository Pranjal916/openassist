"""The feature packages held to the stricter rules: one list, read by the config tests and the ast caps."""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def load(name: str) -> dict[str, list[str]]:
    data = json.loads((HERE / name).read_text(encoding="utf-8"))
    return {key: value for key, value in data.items() if not key.startswith("_")}


PYTHON_GLOBS = load("strict_packages.json")["python"]


def python_files() -> list[Path]:
    """Every .py file the list covers that exists today; a package not built yet contributes none."""
    found: list[Path] = []
    for glob in PYTHON_GLOBS:
        target = ROOT / glob.removesuffix("/**")
        if target.is_file():
            found.append(target)
        elif target.is_dir():
            found.extend(sorted(target.rglob("*.py")))
    return found


def mypy_modules() -> tuple[list[str], list[str]]:
    """(strict, relaxed) module patterns the list implies."""
    strict: list[str] = []
    relaxed: list[str] = []
    for glob in PYTHON_GLOBS:
        base = glob.removesuffix("/**").removesuffix(".py").replace("/", ".")
        folder = ROOT / glob.removesuffix("/**")
        if glob.endswith(".py"):
            strict.append(base)
        elif base.endswith(".domain") or ((folder / "__init__.py").is_file() and not (folder / "domain").is_dir()):
            strict.append(base + ".*")
        else:
            strict += [base + ".domain.*", base + ".ports"]
            relaxed.append(base + ".app.*")
    return strict, relaxed


def typed_paths() -> list[Path]:
    """The files and directories mypy should be pointed at: the modules above that exist."""
    paths = []
    for pattern in sum(mypy_modules(), []):
        target = ROOT / pattern.removesuffix(".*").replace(".", "/")
        target = target if target.is_dir() else target.with_suffix(".py")
        if target.exists():
            paths.append(target)
    return paths
