"""Each runner process mints its own boot id, so a restart clears what a ticket for the old boot could replay into."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CODE = "from core.sandbox.runner import ticket; print(ticket.BOOT_ID)"


def _boot_id() -> str:
    done = subprocess.run([sys.executable, "-c", CODE], cwd=REPO, capture_output=True, text=True,
                          timeout=60, check=True, start_new_session=True)
    return done.stdout.strip()


def test_two_fresh_interpreters_print_two_different_non_empty_boot_ids():
    first, second = _boot_id(), _boot_id()
    assert first and second
    assert first != second
