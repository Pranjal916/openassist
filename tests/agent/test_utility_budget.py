"""The client that writes the checkpoint is built with the budget (`budget_remaining`), as the background role's is (`core/jobs/asker.py`)."""

from __future__ import annotations

from core.compaction.adapters import loop as loop_adapter
from core.inference import model as model_mod
from core.settings.budget import budget_remaining
from tests.doubles import fresh_db


def test_the_summariser_role_is_built_with_the_budget(tmp_path, monkeypatch):
    conn = fresh_db(tmp_path / "openassist.db")
    built, run_client = [], object()
    monkeypatch.setattr(model_mod, "client_for", lambda role="chat", **kw: built.append((role, kw)) or "the summariser's client")
    monkeypatch.setattr(loop_adapter.dial_mod, "current", lambda: type("D", (), {"summariser": lambda self: ("anthropic", "claude-sonnet-5")})())

    client, model = loop_adapter.chosen(run_client, "big", budget=budget_remaining(conn))

    assert (client, model) == ("the summariser's client", "claude-sonnet-5")
    assert built == [("chat", {"provider": "anthropic", "model": "claude-sonnet-5", "budget_remaining_usd": budget_remaining(conn)})]
    conn.close()
