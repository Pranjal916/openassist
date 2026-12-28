"""The bounds on kept prompt and response text come from `config/policy.json`'s agent block, are read once at import."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.settings import retention
from tests.doubles import fresh_db

ROOT = Path(__file__).resolve().parent.parent.parent
SHIPPED = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))
KEYS = ("retention_days_short", "retention_days_long", "retention_days_max")
AUTH = {"Authorization": "Bearer retention-test-token"}


def _import_with(tmp_path, **agent) -> subprocess.CompletedProcess:
    block = dict(SHIPPED["agent"])
    for key, value in agent.items():
        if value is ...:
            del block[key]
        else:
            block[key] = value
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({**SHIPPED, "agent": block}), encoding="utf-8")
    env = {**os.environ, "OPENASSIST_POLICY_PATH": str(path)}
    return subprocess.run(
        [sys.executable, "-c",
         "from core.settings import retention; print(retention.options(), retention.CEILING)"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_the_shipped_policy_offers_seven_and_thirty_up_to_thirty():
    assert [SHIPPED["agent"][k] for k in KEYS] == [7, 30, 30]
    assert retention.options() == (7, 30) and retention.CEILING == 30


@pytest.mark.parametrize("key", KEYS)
def test_a_planted_policy_missing_a_key_stops_the_process_naming_it(tmp_path, key):
    got = _import_with(tmp_path, **{key: ...})
    assert got.returncode != 0 and f"agent.{key}" in got.stderr


def test_a_planted_policy_with_a_ceiling_below_a_day_count_offers_only_what_fits(tmp_path):
    got = _import_with(tmp_path, retention_days_max=10)
    assert got.returncode == 0, got.stderr[-400:]
    assert got.stdout.split()[0:2] == ["(7,)", "10"]


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "retention-test-token")
    path = tmp_path / "openassist.db"
    c = fresh_db(path)
    c.close()
    return TestClient(create_app(path))


def _row(api):
    return next(s for s in api.get("/api/v1/settings", headers=AUTH).json()["settings"]
                if s["key"] == "retention.days")


def test_the_lever_is_off_until_turned_and_carries_the_days_on_offer(api):
    row = _row(api)
    assert row["value"] == 0 and row["source"] == "default" and "inert" not in row
    assert row["choices"] == ["7", "30"] and row["label"] == "Keep prompt and response text"


def test_the_help_line_is_the_pages_with_its_curly_apostrophe(api):
    assert _row(api)["help"] == (
        "Off: the trace keeps sizes and token counts, not the words. On: the composed prompt "
        "and each call\u2019s text are kept for the days you choose.")


@pytest.mark.parametrize("days", [0, 7, 30])
def test_a_put_within_the_ceiling_is_kept(api, days):
    assert api.put("/api/v1/settings", headers=AUTH,
                   json={"values": {"retention.days": days}}).status_code == 200
    assert _row(api)["value"] == days


def test_a_put_above_the_ceiling_is_clamped_and_says_so(api):
    assert api.put("/api/v1/settings", headers=AUTH,
                   json={"values": {"retention.days": 400}}).status_code == 200
    row = _row(api)
    assert row["value"] == 400 and "retention_days_max" in row["inert"]


@pytest.mark.parametrize("bad", [-1, 1.5, "week", True])
def test_a_value_that_is_not_off_or_a_day_count_is_refused(api, bad):
    assert api.put("/api/v1/settings", headers=AUTH,
                   json={"values": {"retention.days": bad}}).status_code == 400
