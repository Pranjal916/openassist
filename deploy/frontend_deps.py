#!/usr/bin/env python3
"""`make ui-journeys`' first step: the frontend's dependencies match `frontend/package-lock.json`, or `npm ci` makes them so.

A checkout's `frontend/node_modules` goes stale when the lockfile moves (the 2026-10-16 nightly ran from one installed
before `@playwright/test` joined it, Playwright could not load its config, and the line read `0/0 journeys passed`).
This runs BEFORE `playwright install`, in the checkout it lives in: it compares `node_modules` to the lockfile, runs
`npm ci --prefix frontend` when a dependency is missing or at another version (and says which, and why), checks again, and
ends in a named setup failure, never a count of journeys, when it is still not so.

Stale means: a direct dependency has no `node_modules/<name>/package.json`; `node_modules/.package-lock.json` (npm's own
record of what it installed) is missing; or it lacks a lockfile package, or holds one at another version. Platform-only
(`optional`, `os`, `cpu`) packages may be absent. `OPENASSIST_FRONTEND_DEPS_SECS` bounds the install; unset, there is no bound.
The last line of a failure starts `ui-journeys:`, the prefix of `make ui-journeys`'s own last line.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SECS_ENV = "OPENASSIST_FRONTEND_DEPS_SECS"


def _packages(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")).get("packages") or {}


def stale(frontend: Path) -> list[str]:
    """What is wrong with `frontend/node_modules` against `frontend/package-lock.json`, one phrase each, direct
    dependencies first; empty when it is current."""
    lock = _packages(frontend / "package-lock.json")
    root = lock.get("") or {}
    direct = sorted({**(root.get("dependencies") or {}), **(root.get("devDependencies") or {})})
    problems = [f"{name} is not installed" for name in direct
                if not (frontend / "node_modules" / name / "package.json").is_file()]
    hidden_path = frontend / "node_modules" / ".package-lock.json"
    if not hidden_path.is_file():
        return problems + ["node_modules/.package-lock.json is missing"]
    try:
        hidden = _packages(hidden_path)
    except (OSError, ValueError):
        return problems + ["node_modules/.package-lock.json cannot be read"]
    for key, entry in sorted(lock.items()):
        if not key.startswith("node_modules/") or entry.get("link"):
            continue
        name, have = key.split("node_modules/")[-1], hidden.get(key)
        if have is None:
            if not (entry.get("optional") or entry.get("os") or entry.get("cpu")):
                problems.append(f"{name} {entry.get('version')} is not installed")
        elif have.get("version") != entry.get("version"):
            problems.append(f"{name} is {have.get('version')}, the lockfile has {entry.get('version')}")
    return problems


def _says(problems: list[str]) -> str:
    return "; ".join(dict.fromkeys(problems))


def ensure(repo: Path, label: str = "ui-journeys") -> int:
    """0 when the dependencies are current (after `npm ci` if they were not), else 1 with the named failure."""
    frontend = repo / "frontend"
    try:
        before = stale(frontend)
    except (OSError, ValueError) as exc:
        print(f"{label}: setup FAILED, frontend/package-lock.json cannot be read ({type(exc).__name__}: {exc})", flush=True)
        return 1
    if not before:
        print("frontend dependencies: node_modules matches frontend/package-lock.json, npm ci skipped", flush=True)
        return 0
    print(f"frontend dependencies: node_modules disagrees with frontend/package-lock.json ({_says(before)}); "
          "running npm ci --prefix frontend", flush=True)
    bound = os.environ.get(SECS_ENV)
    try:
        ran = subprocess.run(["npm", "ci", "--prefix", "frontend"], cwd=repo, check=False,
                             timeout=int(bound) if bound else None)
        died = "" if ran.returncode == 0 else f"npm ci exited {ran.returncode}"
    except subprocess.TimeoutExpired:
        died = f"npm ci did not finish within {bound}s"
    except OSError as exc:
        died = f"npm ci could not start ({type(exc).__name__}: {exc})"
    after = stale(frontend)
    if died or after:
        why = "; ".join(x for x in (died, _says(after)) if x)
        print(f"{label}: setup FAILED, frontend dependencies are not installed from frontend/package-lock.json: {why}",
              flush=True)
        return 1
    print("frontend dependencies: npm ci made node_modules match frontend/package-lock.json", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", type=Path, default=REPO, help="the checkout whose frontend/ to check")
    parser.add_argument("--label", default="ui-journeys", help="the prefix of a failure line")
    args = parser.parse_args(argv)
    return ensure(args.repo, args.label)


if __name__ == "__main__":
    sys.exit(main())
