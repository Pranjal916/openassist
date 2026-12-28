"""`GET /api/v1/policy`: the bounds the Policy page draws, from the policy file and the owner's overlay."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.security import rails
from core.settings import bounds

TOKEN = "policy-route-test-token"
SHIPPED = Path(__file__).resolve().parents[2] / "config" / "policy.json"
SECRET = "sk-A-VALUE-THAT-MUST-NEVER-REACH-THE-PAGE"


@pytest.fixture
def env(tmp_path, monkeypatch):
    policy = tmp_path / "policy.json"
    shutil.copy(SHIPPED, policy)
    overlay = tmp_path / "policy-overlay.json"
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(overlay))
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()
    return TestClient(create_app(tmp_path / "openassist.db")), policy, overlay


def _rows(client) -> dict:
    answer = client.get("/api/v1/policy", headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 200, answer.text
    return {row["key"]: row for row in answer.json()["bounds"]}


def test_every_served_bound_the_file_carries_reads_its_value_range_and_source(env):
    client, policy, _ = env
    got = _rows(client)
    document = json.loads(policy.read_text(encoding="utf-8"))
    assert list(got) == list(bounds.SERVED)
    assert {k: got["max_bash_seconds"][k] for k in ("key", "value", "kind", "range", "source", "floor")} == {
        "key": "max_bash_seconds", "value": document["max_bash_seconds"],
        "kind": "number", "range": [60, 86400], "source": "the file", "floor": False}
    assert got["max_subagent_slots"]["value"] == document["max_subagent_slots"]
    assert got["agent.local_window_tokens"]["value"] == document["agent"]["local_window_tokens"]
    assert {row["source"] for row in got.values() if row["file"]} == {"the file"}


def test_a_bound_is_inside_its_range_and_a_switch_has_none(env):
    got = _rows(env[0])
    for row in got.values():
        if row["range"] is not None:
            low, high = row["range"]
            assert low <= row["value"] <= high, row
    assert got["pause_irreversible"]["kind"] == "bool" and got["pause_irreversible"]["range"] is None


def test_the_shipped_ranges_contain_the_shipped_values():
    document = json.loads(SHIPPED.read_text(encoding="utf-8"))
    served = {row["key"]: row for row in bounds.rows()}
    for key in document["ranges"]:
        assert served[key]["range"] is not None, f"{key} has a range in config/policy.json the row does not carry"
    for row in served.values():
        if row["range"] is not None:
            assert row["range"][0] <= row["value"] <= row["range"][1], row
    assert set(document["ranges"]) <= set(bounds.SERVED)


def test_the_floor_carries_the_flag_and_nothing_else_does(env):
    got = _rows(env[0])
    assert [k for k, row in got.items() if row["floor"]] == ["pause_irreversible"]


def test_an_overlay_value_inside_the_range_reads_you_and_the_file_stays_untouched(env, monkeypatch):
    monkeypatch.setattr(rails, "OVERLAY_KEYS", (*rails.OVERLAY_KEYS, "agent", "max_bash_seconds"))
    client, policy, overlay = env
    before = policy.read_bytes()
    overlay.write_text(json.dumps({"agent": {"max_memory_snapshots": 12}, "max_bash_seconds": 600}), encoding="utf-8")
    got = _rows(client)
    assert got["agent.max_memory_snapshots"]["value"] == 12 and got["agent.max_memory_snapshots"]["source"] == "you"
    assert got["max_bash_seconds"]["value"] == 600 and got["max_bash_seconds"]["source"] == "you"
    assert got["agent.max_answer_tokens"]["source"] == "the file"
    assert policy.read_bytes() == before


def test_an_overlay_the_rails_do_not_admit_reads_the_file(env):
    client, policy, overlay = env
    document = json.loads(policy.read_text(encoding="utf-8"))
    overlay.write_text(json.dumps({"agent": {"max_memory_snapshots": 12}, "max_bash_seconds": 600}), encoding="utf-8")
    got = _rows(client)
    assert {row["source"] for row in got.values() if row["file"]} == {"the file"}
    assert got["max_bash_seconds"]["value"] == document["max_bash_seconds"]
    assert got["agent.max_memory_snapshots"]["value"] == document["agent"]["max_memory_snapshots"]


@pytest.mark.parametrize("over", [
    {"agent": {"max_memory_snapshots": 101}},      # above the range
    {"agent": {"max_memory_snapshots": 0}},        # below it
    {"agent": {"max_memory_snapshots": "12"}},     # another kind
    {"agent": {"max_memory_snapshots": True}},     # a switch is not a number
    {"pause_irreversible": False},                 # a floor never moves
])
def test_an_overlay_value_outside_the_range_the_kind_or_on_a_floor_is_ignored(env, over, monkeypatch):
    monkeypatch.setattr(rails, "OVERLAY_KEYS", (*rails.OVERLAY_KEYS, "agent", "max_bash_seconds", "pause_irreversible"))
    client, _, overlay = env
    overlay.write_text(json.dumps(over), encoding="utf-8")
    got = _rows(client)
    assert {row["source"] for row in got.values() if row["file"]} == {"the file"}
    assert got["pause_irreversible"]["value"] is True


def test_a_key_the_file_lacks_is_left_out(env):
    client, policy, _ = env
    document = json.loads(policy.read_text(encoding="utf-8"))
    del document["agent"]["max_spawned_tasks"], document["max_subagent_slots"]
    policy.write_text(json.dumps(document), encoding="utf-8")
    rails.forget()
    got = _rows(client)
    assert "agent.max_spawned_tasks" not in got and "max_subagent_slots" not in got
    assert "max_bash_seconds" in got


def test_nothing_outside_the_list_and_no_secret_reaches_the_page(env):
    client, policy, overlay = env
    document = json.loads(policy.read_text(encoding="utf-8"))
    document["agent"]["api_secret"] = SECRET
    document["boxes"]["workspace_path"] = "/Users/someone/private"
    document["vault_password"] = SECRET
    policy.write_text(json.dumps(document), encoding="utf-8")
    overlay.write_text(json.dumps({"agent": {"api_secret": SECRET}}), encoding="utf-8")
    rails.forget()
    answer = client.get("/api/v1/policy", headers={"Authorization": f"Bearer {TOKEN}"})
    assert answer.status_code == 200
    assert SECRET not in answer.text and "/Users/someone" not in answer.text
    assert [row["key"] for row in answer.json()["bounds"]] == list(bounds.SERVED)
    assert all(set(row) == {"key", "value", "kind", "range", "source", "floor", "group", "file", "running",
                                    "label", "unit", "display", "note", "range_display"}
               for row in answer.json()["bounds"])


@pytest.mark.anonymous
def test_the_route_asks_for_the_owner(env):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    assert env[0].get("/api/v1/policy", headers=headers).status_code == 200, "control"
    assert env[0].get("/api/v1/policy").status_code == 401, "the autouse bearer must not mask this"


def test_every_bound_comes_with_plain_words_and_no_config_key(env):
    got = _rows(env[0])
    assert set(got) == set(bounds.LABELS), "a served bound needs a row in bounds.LABELS"
    for key, row in got.items():
        assert row["label"] and key not in row["label"] and "_" not in row["label"], row
        assert row["display"] and "_" not in row["display"], row
    assert got["max_bash_seconds"]["display"] == "1 hour"
    assert got["max_bash_seconds"]["range_display"] == {"low": "1 min", "high": "24 hours"}
    assert got["pause_irreversible"]["display"] == "On" and got["pause_irreversible"]["range_display"] is None


@pytest.mark.parametrize("unit,value,said", [
    ("seconds", 45, "45 s"), ("seconds", 600, "10 min"), ("seconds", 90, "1.5 min"), ("seconds", 3600, "1 hour"),
    ("seconds", 7200, "2 hours"), ("words", 2048, "about 1,550 words"), ("levels", 0, "Never"), ("levels", 1, "1 level"),
    ("levels", 3, "3 levels"), ("count", 4, "4"), ("count", 5000, "5,000"), ("days", 1, "1 day"), ("hours", 24, "24 hours"),
    ("percent", 75, "75%"), ("share", 0.5, "50%"), ("mode", "decide", "Enforcing"), ("mode", "observe", "Watching only"), ("bytes", 2_000_000, "2 MB"), ("characters", 12000, "12,000 characters"),
])
def test_a_value_is_said_in_the_unit_a_person_reads(unit, value, said):
    assert bounds.say(unit, value) == said


def test_a_ceiling_whose_running_value_is_another_service_s_says_its_default_and_never_reads_this_environment(env, monkeypatch):
    client, policy, _ = env
    document = json.loads(policy.read_text(encoding="utf-8"))
    monkeypatch.setenv("OPENASSIST_BASH_SECONDS", "60")
    got = _rows(client)
    bash = got["max_bash_seconds"]
    assert (bash["value"], bash["source"], bash["file"]) == (document["max_bash_seconds"], "the file", "config/policy.json")
    assert bash["running"] == {"display": "10 min", "service": "agent"}
    assert got["edge.body_bytes_max"]["running"] == {"display": "200 KB", "service": "edge"}
    share = got["env:OPENASSIST_JOBS_SHARE_OF_DAY"]
    assert (share["source"], share["file"], share["display"], share["running"]["service"]) == ("environment", "", "50%", "vault")
    assert got["agent.max_answer_tokens"]["running"] is None
    assert got["private_check.mode"]["display"] in {"Enforcing", "Watching only"}


def test_every_row_names_its_group_and_file(env):
    got = _rows(env[0])
    assert {row["file"] for row in got.values()} == {"config/policy.json", "config/routing.json", ""}
    assert got["routing:interactive_caps.max_tool_calls"]["file"] == "config/routing.json"
    assert all(row["group"] for row in got.values())
