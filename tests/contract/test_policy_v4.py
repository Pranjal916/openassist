"""Policy v4 — the tool-layer half of the loosening, pinned on the file that ships."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

POLICY = json.loads(
    (Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text(encoding="utf-8"))

SHELL_NAMES = {"bash", "sh", "shell", "run_command", "execute_command"}


def namespaces():
    return POLICY["namespaces"].items()


def test_the_file_is_the_shape_the_gateway_requires():
    """A v3 file makes a v4 gateway refuse to start (fail closed). Better caught here."""
    assert POLICY["version"] >= 4
    assert POLICY["irreversible_bash_patterns"], "the tap list is missing"


def test_the_flow_with_a_tag_list_is_absent_rather_than_empty():
    """The deletion, asserted so it cannot come back as a habit."""
    assert "audited_bash_patterns" not in POLICY


@pytest.mark.parametrize("pattern", [
    "curl", "wget", "ssh", "scp", "rsync", "nc", "git push",
    "npm publish", "pip install", "brew install",
])
def test_what_leaves_the_box_still_stops_for_a_human(pattern):
    assert pattern in POLICY["irreversible_bash_patterns"]


@pytest.mark.parametrize("pattern", ["launchctl", "systemctl", "crontab", "kill", "pkill"])
def test_what_reconfigures_the_machine_still_stops_for_a_human(pattern):
    """Not egress, and not loosened either. These change what runs on the host after the run ends."""
    assert pattern in POLICY["irreversible_bash_patterns"]


@pytest.mark.parametrize("pattern", ["cp", "chmod", "chown", "tee", ">"])
def test_internal_change_is_still_not_on_the_tap(pattern):
    """The half of the loosening that survives its own mechanism."""
    assert pattern not in POLICY["irreversible_bash_patterns"]


def test_a_rename_that_can_clobber_is_on_the_tap_and_one_that_cannot_is_not():
    patterns = POLICY["irreversible_bash_patterns"]
    assert "mv" in patterns
    for read in ("!mv -n", "!mv --no-clobber", "!mv -i", "!mv --interactive"):
        assert read in patterns


def test_deletion_stayed_on_the_tap():
    """Deletion keeps the approval even under "internal actions flow"."""
    tap = POLICY["irreversible_bash_patterns"]
    for pattern in ("r" "m", "shred", "dd", "truncate"):
        assert pattern in tap, f"{pattern} must keep the tap: an internal delete has no undo"


def test_every_shipped_namespace_is_in_the_gateways_conformance_golden():
    """The golden is a table of `config/policy.json`, and nothing made the two agree."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    shipped = json.loads((root / "config" / "policy.json").read_text(encoding="utf-8"))
    declared = set(shipped.get("namespaces", shipped))

    golden = (root / "gateway" / "internal" / "policy" / "testdata" / "decisions.golden"
              ).read_text(encoding="utf-8")
    covered = {line.split("\t")[0] for line in golden.splitlines() if line.strip()}

    missing = sorted(declared - covered)
    assert not missing, (
        f"{missing} are namespaces in the shipped policy with no rows in the gateway's "
        f"conformance golden. Regenerate it — `go -C gateway test ./internal/policy/ "
        f"-run TestPolicyConformance -update -count=1` — and READ the diff: a new namespace "
        f"should decide like its nearest sibling, and anything else moving is the change "
        f"this golden exists to show you.")

    # The other direction: a row for a namespace the policy dropped. `not-a-namespace` is the golden's
    # own synthetic case and the one row that must not be declared.
    stale = sorted(covered - declared - {"not-a-namespace"})
    assert not stale, (
        f"{stale} have rows in the conformance golden and are not in the shipped policy — "
        f"the table is asserting decisions about namespaces that no longer exist")
