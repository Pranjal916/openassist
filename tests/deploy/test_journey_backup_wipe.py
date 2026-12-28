"""The backup wall's wipe: the tripwire refuses an unforced reindex past its floor, and the forced one takes the count to zero."""

from __future__ import annotations

import json
import re
import subprocess

import pytest
from tests.deploy import journey_view

TRIPWIRE = "every note in the folder"


journey = pytest.fixture(journey_view.load, name="journey")


class Host:
    """The container's counts and reindex verb: unforced refuses once `wipe_min` are indexed, forced drops them."""

    def __init__(self, indexed: int, *, wipe_min: int = 3, guard: bool = True, force_works: bool = True):
        self.files, self.indexed, self.wipe_min = indexed, indexed, wipe_min
        self.guard, self.force_works = guard, force_works
        self.reindexes: list[list[str]] = []

    def counts(self, _bearer):
        return {"files": self.files, "indexed": self.indexed}

    def in_console(self, python, **_kw):
        if "unlink" in python:
            self.files = 0
            return json.dumps({"removed": [f"/memory/n{i}.md" for i in range(self.indexed)]})
        n = int(re.search(r"n = (\d+)", python).group(1))
        return json.dumps(TRIPWIRE if n >= self.wipe_min else "")

    def compose(self, *args, **_kw):
        self.reindexes.append(list(args))
        if "--force" in args:
            if self.force_works:
                self.indexed = 0
            return subprocess.CompletedProcess(args, 0, json.dumps({"removed": 1, "refused": []}), "")
        if self.indexed >= self.wipe_min and self.guard:
            return subprocess.CompletedProcess(
                args, 1, json.dumps({"refused": [f"{self.indexed} of {self.indexed} notes — {TRIPWIRE}."]}), "")
        self.indexed = 0
        return subprocess.CompletedProcess(args, 0, json.dumps({"removed": 1, "refused": []}), "")


def _run(journey, monkeypatch, host):
    said: dict[str, tuple[bool, str]] = {}
    monkeypatch.setattr(journey, "say", lambda label, ok, detail="": said.__setitem__(label, (ok, detail)))
    monkeypatch.setattr(journey, "_note_counts", host.counts)
    monkeypatch.setattr(journey, "in_console", host.in_console)
    monkeypatch.setattr(journey, "compose", host.compose)
    wiped, before = journey._wipe_the_notes_and_reindex("b")
    return said, wiped, before


def _verdict(said, needle):
    (ok, _), = [v for k, v in said.items() if needle in k]
    return ok


def test_five_indexed_notes_the_guard_holds_and_force_takes_the_count_to_zero(journey, monkeypatch):
    host = Host(5)
    said, wiped, before = _run(journey, monkeypatch, host)
    assert before == {"files": 5, "indexed": 5} and len(wiped["removed"]) == 5
    assert _verdict(said, "refused by the tripwire")
    assert _verdict(said, "count goes with them")
    assert [a[-1] for a in host.reindexes] == ["reindex", "--force"]


def test_two_indexed_notes_are_under_the_tripwire_and_only_the_forced_wall_is_asked(journey, monkeypatch):
    said, _wiped, _before = _run(journey, monkeypatch, Host(2))
    assert not [k for k in said if "refused by the tripwire" in k]
    assert _verdict(said, "count goes with them") and _verdict(said, "probe answered"), "an empty answer is green"


@pytest.mark.parametrize("host, wall", [(dict(guard=False), "refused by the tripwire"),
                                        (dict(force_works=False), "count goes with them")])
def test_negative_control_a_reindex_that_misbehaves_turns_its_wall_red(journey, monkeypatch, host, wall):
    said, _w, _b = _run(journey, monkeypatch, Host(5, **host))
    assert not _verdict(said, wall)


def test_negative_control_a_failed_tripwire_probe_is_its_own_red_wall_naming_what_it_printed(journey, monkeypatch):
    host = Host(5)
    real = host.in_console
    host.in_console = lambda python, **kw: ("Traceback (most recent call last):\nAttributeError: removal_tripwire"
                                        if "removal_tripwire" in python else real(python, **kw))
    said, _w, _b = _run(journey, monkeypatch, host)
    (ok, detail), = [v for k, v in said.items() if "probe answered" in k]
    assert not ok and "AttributeError" in detail
