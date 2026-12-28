"""The security reviewer's model is the owner's setting (`models.reviewer`, Settings > Safety);
`OPENASSIST_REVIEWER_MODEL` is only its default.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.inference import modelcache
from core.security import reviewer
from tests.doubles import fresh_db

KEY = "models.reviewer"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(reviewer.MODEL_ENV, raising=False)
    modelcache.remember("ollama-local", ["qwen3.8", "qwen2.5:7b-instruct"])
    db_path = tmp_path / "openassist.db"
    fresh_db(db_path).close()
    return TestClient(create_app(db_path))


def _row(api) -> dict:
    return next(s for s in api.get("/api/v1/settings").json()["settings"] if s["key"] == KEY)


def _put(api, value):
    return api.put("/api/v1/settings", json={"values": {KEY: value}})


def test_with_nothing_set_the_reviewer_is_the_runs_own_chain_and_the_lever_says_so(api):
    row = _row(api)
    assert row["value"] == "chain" and row["source"] == "default"
    assert "chain" in row["choices"] and "ollama-local/qwen3.8" in row["choices"]
    assert reviewer.model_pick() is None


def test_the_environment_is_the_default_the_lever_shows_and_the_reviewer_reads(api, monkeypatch):
    monkeypatch.setenv(reviewer.MODEL_ENV, "ollama-local/qwen2.5:7b-instruct")
    row = _row(api)
    assert row["value"] == "ollama-local/qwen2.5:7b-instruct" and row["source"] == "default"
    assert reviewer.model_pick() == ("ollama-local", "qwen2.5:7b-instruct")


def test_a_pick_the_owner_turned_beats_the_environment_and_chain_beats_it_too(api, monkeypatch):
    monkeypatch.setenv(reviewer.MODEL_ENV, "ollama-local/qwen2.5:7b-instruct")
    assert _put(api, "ollama-local/qwen3.8").status_code == 200
    assert _row(api)["value"] == "ollama-local/qwen3.8" and _row(api)["source"] == "set"
    assert reviewer.model_pick() == ("ollama-local", "qwen3.8")
    assert _put(api, "chain").status_code == 200
    assert reviewer.model_pick() is None, "the owner chose the run's chain over the environment's model"
    assert _put(api, "ollama-local/qwen2.5:7b-instruct").status_code == 200
    assert _row(api)["source"] == "default" and reviewer.model_pick() == ("ollama-local", "qwen2.5:7b-instruct")


def test_a_model_no_enrolled_provider_lists_is_refused_and_changes_nothing(api):
    assert _put(api, "ollama-local/not-a-model").status_code == 400
    assert _put(api, "nonsense").status_code == 400
    assert _row(api)["source"] == "default" and reviewer.model_pick() is None


def test_a_stored_value_that_has_gone_bad_is_the_chain_and_is_named_when_asked_strictly(api, tmp_path):
    from core.tools import overlay as overlay_mod

    overlay_mod.write_key("routing", "reviewer", "nonsense", default="chain", nest="models")
    assert reviewer.model_pick(strict=False) is None
    with pytest.raises(reviewer.ReviewerConfigError, match=KEY):
        reviewer.model_pick()
