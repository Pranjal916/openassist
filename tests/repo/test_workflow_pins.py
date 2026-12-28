"""Every GitHub Actions step runs code somebody else can move: `uses: owner/action@v7`
follows a tag, and a tag can be re-pointed. A full commit sha cannot, so every workflow pins
by sha and keeps the version as a trailing comment."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))

_USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<ref>\S+)(?P<rest>.*)$")
_PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def _unpinned(text: str) -> list[str]:
    """Each `uses:` line that is neither a local action nor a 40-hex-sha pin with a
    trailing `# <version>` comment."""
    bad = []
    for line in text.splitlines():
        found = _USES.match(line)
        if not found:
            continue
        ref, rest = found["ref"], found["rest"].strip()
        if ref.startswith("./"):
            continue
        if not _PINNED.match(ref) or not rest.startswith("#") or len(rest) < 2:
            bad.append(line.strip())
    return bad


def test_there_are_workflows_to_check():
    assert WORKFLOWS, "no workflow files found - this test would pass for the wrong reason"


def test_every_workflow_step_pins_its_action_by_full_commit_sha():
    unpinned = {w.name: _unpinned(w.read_text()) for w in WORKFLOWS}
    unpinned = {name: lines for name, lines in unpinned.items() if lines}
    assert not unpinned, f"actions not pinned by a 40-hex sha with a version comment: {unpinned}"


def test_a_passing_twin_proves_the_pin_check_refuses_a_tag_and_a_bare_sha():
    assert _unpinned("      - uses: actions/checkout@v7\n")
    assert _unpinned("      - uses: actions/checkout@" + "a" * 40 + "\n")
    assert not _unpinned("      - uses: actions/checkout@" + "a" * 40 + " # v7\n")
    assert not _unpinned("      - uses: ./.github/actions/local\n")
