"""No source file under gateway/, core/, hostd/ or frontend/src grows past 900 lines."""

from __future__ import annotations

from pathlib import Path

from tests.architecture.strict_packages import ROOT

CAP = 900
TREES = {"gateway": (".go",), "core": (".py",), "hostd": (".py",), "frontend/src": (".ts", ".tsx")}
SKIPPED_DIRS = {"node_modules", "__pycache__", "tests", "testdata", "dist"}

# path -> its line count when listed; it may only go down.
ALLOWED = {
    "frontend/src/contract/wire.ts": 1402,
}


def _is_test(path: Path) -> bool:
    name = path.name
    return (name.endswith(("_test.go", ".d.ts")) or name.startswith("test_")
            or ".test." in name or ".spec." in name)


def source_files() -> dict[str, int]:
    """Every source file in the capped trees, as its repo path and line count."""
    found: dict[str, int] = {}
    for tree, suffixes in TREES.items():
        for path in (ROOT / tree).rglob("*"):
            rel = path.relative_to(ROOT)
            if (path.suffix not in suffixes or not path.is_file() or _is_test(path)
                    or SKIPPED_DIRS.intersection(rel.parts)):
                continue
            found[rel.as_posix()] = len(path.read_text(encoding="utf-8").splitlines())
    return found


def violations(files: dict[str, int]) -> list[str]:
    """Every file over its ceiling (the allowlist's, else the cap), and every stale allowlist row."""
    found = []
    for path, lines in sorted(files.items()):
        ceiling = ALLOWED.get(path, CAP)
        if lines > ceiling:
            found.append(f"{path} has {lines} lines, over its ceiling of {ceiling}: split it by concept")
    for path, ceiling in sorted(ALLOWED.items()):
        lines = files.get(path)
        if lines is None or lines <= CAP:
            found.append(f"{path} is no longer over {CAP} lines: drop it from ALLOWED")
        elif lines < ceiling:
            found.append(f"{path} shrank to {lines} lines: lower its ceiling in ALLOWED to match")
    return found


def test_no_source_file_outgrows_its_ceiling():
    found = violations(source_files())
    assert not found, "\n".join(found)


def test_the_cap_bites():
    files = {"a.go": CAP + 1, "b.ts": CAP, "frontend/src/contract/wire.ts": 1000}
    assert violations(files) == [
        f"a.go has {CAP + 1} lines, over its ceiling of {CAP}: split it by concept",
        "frontend/src/contract/wire.ts shrank to 1000 lines: lower its ceiling in ALLOWED to match",
    ]
    assert violations({**files, "frontend/src/contract/wire.ts": 1403}) == [
        f"a.go has {CAP + 1} lines, over its ceiling of {CAP}: split it by concept",
        "frontend/src/contract/wire.ts has 1403 lines, over its ceiling of 1402: split it by concept",
    ]
