"""The ui-journeys step's dependency check (`deploy/frontend_deps.py`), run through the Makefile's own recipe, against scratch checkouts with a hand-made lockfile and a fake `npm`."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "deploy"))
import frontend_deps  # noqa: E402

UI_LINE = re.compile(r"^ui-journeys: .*$", re.M)


def run_ui_journeys(repo: Path, env: dict, secs: int) -> tuple[str, bool]:
    """`make ui-journeys` in the scratch checkout: its last `ui-journeys:` line, and whether it exited 0 with such a line."""
    done = subprocess.run(["make", "-C", str(repo), "ui-journeys"], env=env, check=False, capture_output=True, text=True, timeout=secs)
    out = (done.stdout or "") + (done.stderr or "")
    print(out, flush=True)
    said = UI_LINE.findall(out)
    return (said[-1] if said else f"ui-journeys: did not run ({done.returncode})"), bool(said) and done.returncode == 0


LOCK = {"packages": {
    "": {"name": "frontend", "devDependencies": {"@playwright/test": "1.64.1", "vite": "5.4.0"}},
    "node_modules/@playwright/test": {"version": "1.64.1", "dev": True},
    "node_modules/vite": {"version": "5.4.0", "dev": True},
    "node_modules/@esbuild/linux-x64": {"version": "0.21.0", "dev": True, "optional": True, "os": ["linux"]},
}}


def _install(root: Path, *, versions=None, leave_out=()) -> None:
    """A node_modules as `npm ci` leaves it: each package's manifest and the hidden lockfile."""
    versions = versions or {}
    hidden = {}
    for key, entry in LOCK["packages"].items():
        if not key or entry.get("optional") or key.removeprefix("node_modules/") in leave_out:
            continue
        name = key.removeprefix("node_modules/")
        version = versions.get(name, entry["version"])
        (root / "node_modules" / name).mkdir(parents=True, exist_ok=True)
        (root / "node_modules" / name / "package.json").write_text(json.dumps({"name": name, "version": version}))
        hidden[key] = {"version": version}
    (root / "node_modules" / ".package-lock.json").write_text(json.dumps({"packages": hidden}))


def _frontend(tmp_path: Path, **kw) -> Path:
    front = tmp_path / "frontend"
    front.mkdir(parents=True)
    (front / "package-lock.json").write_text(json.dumps(LOCK))
    _install(front, **kw)
    return front


def test_a_current_node_modules_is_left_alone_and_a_platform_only_package_may_be_absent(tmp_path):
    assert frontend_deps.stale(_frontend(tmp_path)) == []


def test_a_missing_direct_dependency_is_named(tmp_path):
    front = _frontend(tmp_path, leave_out=("@playwright/test",))
    assert frontend_deps.stale(front)[0] == "@playwright/test is not installed"


def test_a_package_at_another_version_than_the_lockfile_is_named(tmp_path):
    front = _frontend(tmp_path, versions={"vite": "5.3.0"})
    assert frontend_deps.stale(front) == ["vite is 5.3.0, the lockfile has 5.4.0"]


def test_a_node_modules_without_npms_own_record_is_stale(tmp_path):
    front = _frontend(tmp_path)
    (front / "node_modules" / ".package-lock.json").unlink()
    assert frontend_deps.stale(front) == ["node_modules/.package-lock.json is missing"]


def test_no_node_modules_at_all_names_every_direct_dependency(tmp_path):
    front = _frontend(tmp_path)
    shutil.rmtree(front / "node_modules")
    assert frontend_deps.stale(front)[:2] == ["@playwright/test is not installed", "vite is not installed"]


# ------------------------------------------------------------------------------ the step, run for real ----

FAKE_NPM = """#!/bin/sh
echo "$@" >> "$FAKE_NPM_LOG"
if [ "$1" = ci ] && [ -n "$FAKE_NPM_GOOD" ]; then
  rm -rf frontend/node_modules && cp -R "$FAKE_NPM_GOOD" frontend/node_modules
fi
exit "${FAKE_NPM_EXIT:-0}"
"""


def _checkout(tmp_path: Path, **kw) -> Path:
    """A scratch checkout whose Makefile has the REAL ui-journeys recipe and whose browser run is a stand-in line."""
    repo = tmp_path / "repo"
    _frontend(repo, **kw)
    (repo / "deploy").mkdir()
    shutil.copy(REPO / "deploy" / "frontend_deps.py", repo / "deploy" / "frontend_deps.py")
    (repo / "deploy" / "ui_journeys.py").write_text('print("ui-journeys: 3/3 journeys passed")\n')
    real = (REPO / "Makefile").read_text().split("\nui-journeys:", 1)[1].split("\n\n", 1)[0].splitlines()[1:]
    recipe = "\n".join(line for line in real if line.startswith("\t"))
    (repo / "Makefile").write_text(f".PHONY: ui-journeys\nui-journeys:\n{recipe}\n")
    good = tmp_path / "good"
    _install(good)
    npm = tmp_path / "bin" / "npm"
    npm.parent.mkdir()
    npm.write_text(FAKE_NPM)
    npm.chmod(npm.stat().st_mode | stat.S_IXUSR)
    return repo


def _env(tmp_path: Path, *, restores: bool, **extra) -> dict:
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "FAKE_NPM_LOG": str(tmp_path / "npm.log"),
           **extra}
    env.pop("FAKE_NPM_GOOD", None)
    if restores:
        env["FAKE_NPM_GOOD"] = str(tmp_path / "good" / "node_modules")
    return env


def _npm_calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "npm.log"
    return log.read_text().splitlines() if log.exists() else []


def test_a_node_modules_without_playwright_is_reinstalled_before_the_browser_is_installed(tmp_path, capsys):
    repo = _checkout(tmp_path, leave_out=("@playwright/test",))
    note, ok = run_ui_journeys(repo, _env(tmp_path, restores=True), 600)
    out = capsys.readouterr().out
    assert ok and note == "ui-journeys: 3/3 journeys passed"
    assert "@playwright/test is not installed" in out and "running npm ci --prefix frontend" in out
    assert [c.split()[0] for c in _npm_calls(tmp_path)] == ["ci", "--prefix"]
    assert _npm_calls(tmp_path)[0] == "ci --prefix frontend" and "playwright install chromium" in _npm_calls(tmp_path)[1]


def test_a_stale_version_is_reinstalled_too_and_a_current_checkout_is_not(tmp_path, capsys):
    repo = _checkout(tmp_path, versions={"vite": "5.3.0"})
    assert run_ui_journeys(repo, _env(tmp_path, restores=True), 600)[1]
    assert "vite is 5.3.0, the lockfile has 5.4.0" in capsys.readouterr().out
    assert _npm_calls(tmp_path)[0] == "ci --prefix frontend"
    fresh = tmp_path / "again"
    repo = _checkout(fresh)
    assert run_ui_journeys(repo, _env(fresh, restores=True), 600)[1]
    assert "npm ci skipped" in capsys.readouterr().out
    assert not any(c.startswith("ci") for c in _npm_calls(fresh)), "control: a current node_modules is not reinstalled"


def test_playwright_removed_and_not_restored_is_a_named_setup_failure_never_zero_of_zero(tmp_path):
    repo = _checkout(tmp_path, leave_out=("@playwright/test",))
    note, ok = run_ui_journeys(repo, _env(tmp_path, restores=False), 600)
    assert not ok
    assert note.startswith("ui-journeys: setup FAILED, frontend dependencies are not installed from frontend/package-lock.json")
    assert "@playwright/test is not installed" in note and "0/0" not in note
    assert not any("playwright install" in c for c in _npm_calls(tmp_path)), "the browser install never ran"


def test_an_npm_ci_that_fails_is_named_with_its_exit_code(tmp_path):
    repo = _checkout(tmp_path, leave_out=("@playwright/test",))
    note, ok = run_ui_journeys(repo, _env(tmp_path, restores=False, FAKE_NPM_EXIT="7"), 600)
    assert not ok and "npm ci exited 7" in note and note.startswith("ui-journeys: setup FAILED")
