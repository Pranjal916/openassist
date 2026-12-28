"""Curation rules — the timezone rule, the utility role, and the routes."""
from __future__ import annotations

import argparse

import json

import pytest

from tests.doubles import fresh_db


@pytest.fixture


def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


class Scripted:
    """The utility model's answer, scripted: curation is judged on what it does with it."""

    provider = "ollama-local"

    def __init__(self, answer: dict):
        self.answer = answer
        self.asked: list = []

    def chat(self, messages, **kwargs):
        from core.inference.model import ChatResult

        self.asked.append(messages)
        return ChatResult(text=json.dumps(self.answer), model="scripted",
                          provider=self.provider, tokens_in=10, tokens_out=10)


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    conn = fresh_db(db)
    conn.close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    return client


# --------------------------------------------------------------------- the timezone rule ----


def test_memory_day_is_yesterday_in_the_owners_zone_not_utc(monkeypatch):
    """Past UTC midnight but before the owner's, yesterday is the owner's yesterday."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from core.memory.adapters import clock as clock_mod

    monkeypatch.setenv("OPENASSIST_TZ", "America/Los_Angeles")
    assert clock_mod.memory_day(datetime(2026, 9, 24, 0, 30, tzinfo=ZoneInfo("UTC"))) == "2026-09-22"


def test_folder_today_agrees_with_memory_day_across_the_owners_own_midnight(monkeypatch):
    """The day file a claim is written to is the day curation reads."""
    from datetime import datetime, timezone

    from core.memory.adapters import clock as clock_mod
    from core.memory.adapters import folder

    monkeypatch.setenv("OPENASSIST_TZ", "America/Los_Angeles")
    moment = datetime(2026, 9, 24, 1, 30, tzinfo=timezone.utc)
    assert folder.today(moment) == "2026-09-23" == clock_mod.memory_day(moment, days_ago=0)


@pytest.mark.parametrize("day, real", [
    ("2026-09-26", True), ("2028-02-29", True), ("2026-13-40", False), ("2026-9-5", False),
    ("2026-02-29", False), ("", False), (None, False),
])
def test_is_real_day_pairs_the_shape_with_the_calendar(day, real):
    """A day is both `YYYY-MM-DD` and a real calendar date, or it is refused."""
    from core.memory.adapters import folder

    assert folder.is_real_day(day) is real


def test_cli_memory_curate_refuses_a_malformed_day_before_any_run_row(mem, monkeypatch):
    from core.cli import memory as cli_mod

    args = argparse.Namespace(action="curate", query="2026-13-40")
    code = cli_mod._memory_curate(args, mem)
    assert code == 2
    assert mem.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


# ------------------------------------------------------------ the utility role ----


# ---------------------------------------------------------------- the routes ----


def test_memory_changes_lists_a_decision_per_claim(api, monkeypatch):

    api.put("/api/v1/memory/notes/memory/2026-09-23.md",
           json={"text": "# 2026-09-23\n- CODEWORD-ROUTES is a claim — you, chat, "
                        "2026-09-23\n"})

    class Scripted:
        provider = "ollama-local"

        def chat(self, messages, **kwargs):
            from core.inference.model import ChatResult

            return ChatResult(
                text=json.dumps({"promote": [
                    {"from": "D1", "claim": "CODEWORD-ROUTES is a claim",
                     "quote": "CODEWORD-ROUTES is a claim"}], "supersede": []}),
                model="scripted", provider=self.provider, tokens_in=1, tokens_out=1)

    from tests.doubles import use_job_model

    use_job_model(monkeypatch, Scripted())

    pressed = api.post("/api/v1/memory/curate", json={"day": "2026-09-23"})
    assert pressed.status_code == 200, pressed.text
    body = pressed.json()
    assert body["status"] == "ok"
    assert any(d["decision"] == "promoted" and d["claim"] == "CODEWORD-ROUTES is a claim"
              for d in body["decisions"])

    rows = api.get("/api/v1/memory/changes").json()
    assert isinstance(rows, list) and rows
    row = rows[0]
    assert row["what"] == "Kept 1 new thing about you"
    assert isinstance(row["decisions"], list) and row["decisions"]
    assert row["decisions"][0]["decision"] == "promoted"
    assert row["decisions"][0]["audit_id"]
