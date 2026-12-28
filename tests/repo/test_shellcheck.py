"""The shell a stranger runs is shellcheck-clean: `install.sh` and every script under `deploy/`."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _shellcheck() -> str:
    beside = Path(sys.executable).parent / "shellcheck"
    found = str(beside) if beside.exists() else shutil.which("shellcheck")
    assert found, "shellcheck-py is a dev dependency; `uv sync` installs it"
    return found


def _scripts() -> list[str]:
    tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "install.sh", "deploy/*.sh", "deploy/**/*.sh"],
                             capture_output=True, text=True, check=True).stdout.split()
    return sorted(set(tracked) | {"install.sh"})


def test_install_and_deploy_scripts_are_shellcheck_clean():
    scripts = _scripts()
    assert "install.sh" in scripts and "deploy/mint-secrets.sh" in scripts
    done = subprocess.run([_shellcheck(), "-x", "--source-path=SCRIPTDIR", "-f", "gcc", *scripts],
                          cwd=REPO, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_check_is_not_vacuous():
    """An unquoted expansion, the commonest shell bug, is caught."""
    done = subprocess.run([_shellcheck(), "-s", "bash", "-"], input='rm $1\n', capture_output=True, text=True, check=False)
    assert done.returncode != 0 and "SC2086" in done.stdout
