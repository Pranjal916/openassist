"""The analyst's four knobs come from `analyst` in `config/policy.json` and from nowhere else: a missing."""

from __future__ import annotations

import copy
import json

import pytest

from core.jobs import analyst_config
from core.security import rails as rails_mod
from core.jobs.scheduler import schedule as schedule_mod
from core.jobs.scheduler.job import Job
from tests.jobs.analyst_kit import POLICY


def test_the_shipped_policy_carries_all_four_knobs_inside_their_bounds():
    knobs = analyst_config.load(POLICY)
    assert (knobs.silent_days, knobs.pages_per_night, knobs.digest_rows_max, knobs.window_hours) == (3, 3, 5000, 24)
    for key in analyst_config.KEYS:
        low, high = POLICY["analyst"]["bounds"][key]
        assert low <= getattr(knobs, key) <= high


@pytest.mark.parametrize("key", analyst_config.KEYS)
def test_a_missing_knob_refuses_naming_its_key(key):
    doc = copy.deepcopy(POLICY)
    del doc["analyst"][key]
    with pytest.raises(rails_mod.PolicyKeyError, match=f"analyst.{key}"):
        analyst_config.load(doc)


@pytest.mark.parametrize("key, bad", [("silent_days", 0), ("silent_days", 31), ("pages_per_night", 11),
                                      ("digest_rows_max", 99), ("window_hours", 49), ("window_hours", True),
                                      ("window_hours", "24"), ("pages_per_night", 2.5), ("silent_days", None)])
def test_a_knob_outside_its_bounds_or_not_a_whole_number_refuses(key, bad):
    doc = copy.deepcopy(POLICY)
    doc["analyst"][key] = bad
    with pytest.raises(rails_mod.PolicyKeyError, match=f"analyst.{key}"):
        analyst_config.load(doc)


def test_a_missing_or_malformed_bound_refuses_naming_the_bound():
    doc = copy.deepcopy(POLICY)
    del doc["analyst"]["bounds"]["pages_per_night"]
    with pytest.raises(rails_mod.PolicyKeyError, match="analyst.bounds.pages_per_night"):
        analyst_config.load(doc)
    doc = copy.deepcopy(POLICY)
    doc["analyst"]["bounds"]["silent_days"] = [5, 1]
    with pytest.raises(rails_mod.PolicyKeyError, match="analyst.bounds.silent_days"):
        analyst_config.load(doc)


def test_a_missing_block_refuses():
    doc = copy.deepcopy(POLICY)
    del doc["analyst"]
    with pytest.raises(rails_mod.PolicyKeyError, match="analyst is required"):
        analyst_config.load(doc)


def test_a_window_the_sentinel_will_not_let_the_job_read_refuses():
    doc = copy.deepcopy(POLICY)
    doc["jobs"]["analyst"]["reads"][0]["days_back_max"] = 0
    with pytest.raises(rails_mod.PolicyKeyError, match="days_back_max"):
        analyst_config.load(doc)


def test_a_window_is_held_to_exactly_the_days_the_sentinel_answers():
    doc = copy.deepcopy(POLICY)
    doc["analyst"]["window_hours"] = 48      # in bounds, and 48 == 24 * days_back_max
    analyst_config.load(doc)
    doc["jobs"]["analyst"]["reads"][0]["days_back_max"] = 1
    with pytest.raises(rails_mod.PolicyKeyError, match="days_back_max"):
        analyst_config.load(doc)


def _policy_file(tmp_path, monkeypatch, text: str) -> None:
    """The process reads this file as `config/policy.json`, the way a rewrite of the real one would reach it."""
    path = tmp_path / "policy.json"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))


def _less(mutate) -> str:
    doc = copy.deepcopy(POLICY)
    mutate(doc)
    return json.dumps(doc)


BROKEN = {
    "a missing knob": (_less(lambda d: d["analyst"].pop("pages_per_night")), "analyst.pages_per_night"),
    "a missing block": (_less(lambda d: d.pop("analyst")), "analyst is required"),
    "a file that is not JSON": ("{ not json", "analyst is required"),
}


@pytest.mark.parametrize("text, key", list(BROKEN.values()), ids=list(BROKEN))
def test_a_broken_analyst_policy_still_loads_the_schedule_and_only_the_clocks_start_refuses(
        tmp_path, monkeypatch, text, key):
    """`load_jobs` runs before every tick and under every route that lists the schedule."""
    _policy_file(tmp_path, monkeypatch, text)
    jobs = schedule_mod.load_jobs()
    assert "analyst" in [j.name for j in jobs], "the schedule loads, so the tick and the routes go on"
    with pytest.raises(rails_mod.PolicyKeyError, match=key):
        schedule_mod.refuse_broken_knobs(jobs)


def test_the_shipped_policy_passes_the_clocks_start_check(tmp_path, monkeypatch):
    _policy_file(tmp_path, monkeypatch, json.dumps(POLICY))
    schedule_mod.refuse_broken_knobs(schedule_mod.load_jobs())


def test_a_disabled_analyst_needs_no_knobs(tmp_path, monkeypatch):
    _policy_file(tmp_path, monkeypatch, _less(lambda d: d.pop("analyst")))
    off = Job(box="console", name="analyst", task="x", handler="analyst", every="day", at="05:50", tz="UTC", enabled=False)
    schedule_mod.refuse_broken_knobs([off])
