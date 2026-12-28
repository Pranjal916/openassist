"""Line coverage per package, as a report: Python (pytest-cov), the frontend (vitest, v8) and the gateway (go test -cover).

`make coverage` runs this. It GATES NOTHING: every suite's exit code is printed and ignored, no threshold exists, and it is
not a step of `make check`. It prints one table and writes the same table to `coverage/summary.md`.

    uv run python tools/coverage_report.py                         # all three
    uv run python tools/coverage_report.py --only python core/memory core/security
                                                                   # Python only, the tests of those packages, measured on them

A package is `core/<name>` or `hostd` for Python, `frontend/src/<dir>` for the frontend and `gateway/<pkg>` for Go. Go
counts statements, the other two count lines.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "coverage"
Row = tuple[str, str, int, int]  # (suite, package, covered, total)


def _run(cmd: list[str], cwd: Path = ROOT) -> int:
    print("$", " ".join(cmd), flush=True)
    code = subprocess.run(cmd, cwd=cwd, check=False).returncode
    print(f"(exit {code}; report-only, not a gate)", flush=True)
    return code


def _python_package(rel: str) -> str:
    parts = rel.split("/")
    if parts[0] == "core" and len(parts) > 2:
        return f"core/{parts[1]}"
    return "core (top-level modules)" if parts[0] == "core" else parts[0]


def python(packages: list[str]) -> list[Row]:
    """The suite (or, with `packages`, the tests of those packages), measured on `core` and `hostd` (or on `packages`)."""
    report = OUT / "python.json"
    tests = [f"tests/{p.split('/', 1)[-1]}" for p in packages] if packages else []
    sources = packages or ["core", "hostd"]
    _run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-n", "auto", "--dist", "loadgroup",
          "-m", "not real_engine", *[f"--cov={s}" for s in sources], "--cov-report=", f"--cov-report=json:{report}", *tests])
    if not report.exists():
        return []
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for name, entry in json.loads(report.read_text(encoding="utf-8"))["files"].items():
        rel = Path(name).resolve().relative_to(ROOT).as_posix() if Path(name).is_absolute() else name
        bucket = totals[_python_package(rel)]
        bucket[0] += entry["summary"]["covered_lines"]
        bucket[1] += entry["summary"]["num_statements"]
    return [("python", pkg, c, t) for pkg, (c, t) in sorted(totals.items())]


def frontend() -> list[Row]:
    if not (ROOT / "frontend" / "node_modules").is_dir():
        print("frontend: no node_modules (run `npm ci` in frontend/), skipped", flush=True)
        return []
    where = OUT / "frontend"
    _run(["npx", "vitest", "run", "--coverage.enabled", "--coverage.provider=v8", "--coverage.include=src/**", "--coverage.reportOnFailure",
          "--coverage.reporter=json-summary", f"--coverage.reportsDirectory={where}"], cwd=ROOT / "frontend")
    summary = where / "coverage-summary.json"
    if not summary.exists():
        return []
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for name, entry in json.loads(summary.read_text(encoding="utf-8")).items():
        if name == "total":
            continue
        parts = Path(name).resolve().relative_to(ROOT / "frontend").parts
        bucket = totals["/".join(("frontend",) + parts[:2]) if len(parts) > 2 else "frontend/src"]
        bucket[0] += entry["lines"]["covered"]
        bucket[1] += entry["lines"]["total"]
    return [("frontend", pkg, c, t) for pkg, (c, t) in sorted(totals.items())]


def go() -> list[Row]:
    if shutil.which("go") is None:
        print("go: no toolchain, skipped", flush=True)
        return []
    profile = OUT / "go.out"
    _run(["go", "-C", "gateway", "test", "./...", "-count=1", "-covermode=set", f"-coverprofile={profile}"])
    if not profile.exists():
        return []
    module = (ROOT / "gateway" / "go.mod").read_text(encoding="utf-8").split()[1]
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for line in profile.read_text(encoding="utf-8").splitlines()[1:]:
        where, statements, count = line.rsplit(" ", 2)
        package = "gateway" + where.split(":")[0].removeprefix(module).rsplit("/", 1)[0]
        totals[package][1] += int(statements)
        totals[package][0] += int(statements) if int(count) else 0
    return [("go", pkg, c, t) for pkg, (c, t) in sorted(totals.items())]


def table(rows: list[Row]) -> str:
    lines = ["| suite | package | covered | total | % |", "|---|---|---:|---:|---:|"]
    per_suite: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for suite, pkg, covered, total in rows:
        lines.append(f"| {suite} | {pkg} | {covered} | {total} | {100 * covered / total:.1f} |" if total else
                     f"| {suite} | {pkg} | 0 | 0 | - |")
        per_suite[suite][0] += covered
        per_suite[suite][1] += total
    for suite, (covered, total) in per_suite.items():
        if total:
            lines.append(f"| **{suite}** | **all** | **{covered}** | **{total}** | **{100 * covered / total:.1f}** |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", choices=("python", "frontend", "go"))
    parser.add_argument("packages", nargs="*", help="with --only python: the core packages to measure, e.g. core/memory")
    args = parser.parse_args(argv)
    OUT.mkdir(exist_ok=True)
    rows: list[Row] = []
    if args.only in (None, "python"):
        rows += python(args.packages)
    if args.only in (None, "frontend"):
        rows += frontend()
    if args.only in (None, "go"):
        rows += go()
    text = table(rows)
    (OUT / "summary.md").write_text(text, encoding="utf-8")
    print(text, end="")
    print(f"written to {(OUT / 'summary.md').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
