"""The door's own card spells out what acts and what looks alike as the gateway's does (rt-13)."""

from __future__ import annotations

import json
from pathlib import Path

import core.security.approvals  # noqa: F401  (approval_card is imported through its home)
from core.security.approval_card import LOOKALIKE, _rendered, host_field, path_field, visible_text
from tests.security.attacks import attack

FIXTURE = json.loads((Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "card-characters.json").read_text(encoding="utf-8"))


def test_every_case_of_the_shared_fixture():
    assert FIXTURE["notice"] == LOOKALIKE
    assert len(FIXTURE["cases"]) >= 36
    for case in FIXTURE["cases"]:
        read = {"host": host_field, "path": path_field}.get(case["kind"], visible_text)
        assert read(case["text"]) == (case["want"], case["lookalike"]), case["name"]


def test_the_doors_rendering_opens_with_the_notice_and_never_carries_the_raw_character():
    card = _rendered({"url": "https://exаmple.com/reset"})
    assert card.startswith(LOOKALIKE + "\n") and "а" not in card and "ex\\u0430mple" in card
    bidi = _rendered({"command": "echo hi ‮txt", "description": "d"})
    assert "‮" not in bidi and "\\u202e" in bidi and LOOKALIKE not in bidi
    readable = _rendered({"body": "Привет, как дела?"})
    assert "Привет, как дела?" in readable and "\\u" not in readable and LOOKALIKE not in readable


def test_the_doors_rendering_leaves_an_accented_file_name_readable_in_a_path_field_and_where_no_host_can_end_as_it_does():
    name = "/home/u/caf\u00e9-menu.pdf"
    readable = _rendered({"path": name})
    assert name in readable and LOOKALIKE not in readable and "\\u" not in readable
    # `.zip` is a top-level domain, so in a command the name can be a host; `.pdf` is none, so it is a file name wherever it stands.
    command = _rendered({"command": "cat " + name.replace(".pdf", ".zip")})
    assert command.startswith(LOOKALIKE + "\n") and "caf\\u00e9-menu.zip" in command
    body = _rendered({"body": "Voici mon \u00e9t\u00e9-menu.pdf"})
    assert "\u00e9t\u00e9-menu.pdf" in body and LOOKALIKE not in body and "\\u" not in body


@attack("rt-13")
def test_the_doors_rendering_of_a_lone_path_reads_its_anchor_and_each_part_on_its_own():
    """The door's own card read a lone path value as a file name whatever it held, so a bare accented host under `path` showed raw."""
    accented_host = "ex" + chr(0xE1) + "mple.com"
    bare = _rendered({"path": accented_host})
    after_space = _rendered({"path": "/tmp/report.pdf p" + chr(0xE0) + "ypal.com"})
    fake_slash = _rendered({"path": "/home/u/docs" + chr(0x2215) + ".." + chr(0x2215) + "etc"})
    assert bare.startswith(LOOKALIKE + "\n") and chr(0xE1) not in bare
    assert after_space.startswith(LOOKALIKE + "\n") and chr(0xE0) not in after_space and "p\\u00e0ypal.com" in after_space
    assert fake_slash.startswith(LOOKALIKE + "\n") and chr(0x2215) not in fake_slash
