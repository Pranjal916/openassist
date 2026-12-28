"""Where a subsystem's source lives, for the tests that read it as TEXT."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def modules(rel: str) -> list[Path]:
    """Every file a subsystem is made of, `_base` first and `__init__` last.

    Ordered rather than left to whatever the filesystem returns, because a test that slices
    this text by index (the stream-frame check does) needs the order stable across machines.
    A subsystem that is still a single module answers with that one file.
    """
    single = ROOT / f"{rel}.py"
    if single.is_file():
        return [single]

    package = ROOT / rel
    if not package.is_dir():
        return []
    special = {"__init__.py", "__main__.py"}
    ordinary = sorted(p for p in package.glob("*.py") if p.name not in special)
    base = package / "_base.py"
    ordered = ([base] if base.exists() else []) + [p for p in ordinary if p != base]
    return ordered + [package / name for name in sorted(special)
                      if (package / name).is_file()]


def source(rel: str) -> str:
    """All of it, concatenated — what a test that used to `read_text()` one file wants."""
    return "\n".join(p.read_text(encoding="utf-8") for p in modules(rel))


def module(rel: str, name: str) -> str:
    """One module's source, e.g. `module("core/api/v1", "runs")`."""
    return (ROOT / rel / f"{name}.py").read_text(encoding="utf-8")


def relative_names(rel: str) -> list[str]:
    """Repo-relative paths, for a check whose failure message should name a file."""
    return [p.relative_to(ROOT).as_posix() for p in modules(rel)]


def go_modules(rel: str = "gateway") -> list[Path]:
    """Every Go source file in a subsystem, tests excluded.

    The same lesson as `modules`, in the other language. `gateway/` was eight files in one
    flat `package main` and is now `cmd/gateway` plus six `internal/` packages; four Python
    tests read those files as TEXT, and one of them globbed `gateway/*.go` — a glob that
    after the move matches nothing and asserts nothing, which is the failure that reads as a
    pass. It raises on an empty result for exactly that reason.
    """
    package = ROOT / rel
    found = sorted(p for p in package.rglob("*.go") if not p.name.endswith("_test.go"))
    if not found:
        raise FileNotFoundError(
            f"no Go source under {rel}/ — a check that reads it as text would now be "
            f"asserting over an empty string rather than failing")
    return found


def go_source(rel: str = "gateway") -> str:
    """All of it, concatenated — what a test that used to `read_text()` one file wants."""
    return "\n".join(p.read_text(encoding="utf-8") for p in go_modules(rel))
