"""The Act sentence's box (`gateway/testdata/act-promise.json` names this file as its proof): the runner has no network, no mount but its own socket volume, and a `/workspace` tmpfs a restart empties."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RUNNER = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["runner"]
BOX = next(s for s in json.loads((ROOT / "gateway" / "testdata" / "act-promise.json").read_text())["sentences"] if s["name"] == "box")


def test_this_file_is_what_proves_the_box_sentence():
    assert BOX["proved_by"] == "tests/deploy/test_act_box.py"
    assert BOX["text"] in json.loads((ROOT / "gateway" / "testdata" / "act-promise.json").read_text())["free"]


def test_the_box_has_no_network():
    assert RUNNER["network_mode"] == "none"
    assert "networks" not in RUNNER


def test_the_box_holds_none_of_your_files():
    assert RUNNER.get("volumes") == ["runner:/run/openassist"]
    assert "env_file" not in RUNNER


def test_its_workspace_is_a_tmpfs_a_restart_empties():
    assert any(str(t).split(":", 1)[0] == "/workspace" for t in RUNNER["tmpfs"])
