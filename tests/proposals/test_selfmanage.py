"""OpenAssist changing OpenAssist, and the one line it must not cross."""

from __future__ import annotations

import pytest

from core.settings import selfmanage as sm
from core.settings import store as settings_mod
from core.db import migrate as migrations
from tests.doubles import fresh_db


@pytest.fixture(autouse=True)
def _a_clock_is_watching(monkeypatch):
    """A press is refused where nothing would sweep the row, which is right and is its own test."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def test_raising_a_spend_cap_pauses_and_lowering_it_does_not(conn):
    """THE WHOLE BOUNDARY, in one test, both ways round."""
    up = sm.plan_setting(conn, "caps.metered_budget_usd_per_day", 50.0)
    assert up.verdict == "pause"
    assert "spend more" in up.why
    assert settings_mod.get(conn, "caps.metered_budget_usd_per_day") == 5.0, "planning changed something"

    down = sm.plan_setting(conn, "caps.metered_budget_usd_per_day", 1.0)
    assert down.verdict == "flow", 'lowering a cap asked for permission'


def test_widening_a_new_chat_s_mode_needs_the_owner_s_tap_and_narrowing_it_does_not(conn):
    """The mode decides which workspace calls skip a card, so an agent that widens it lets its own later calls through. Widening pauses for the
    owner's tap whatever row the lever has; narrowing flows (queue: chat.mode widening gap)."""
    settings_mod.set_value(conn, "chat.mode", "manual", source="owner")
    for wider in ("plan", "accept_edits", "auto"):
        up = sm.plan_setting(conn, "chat.mode", wider)
        assert up.verdict == "pause", f"manual -> {wider} flowed with no tap"
    assert settings_mod.get(conn, "chat.mode") == "manual", "planning changed something"

    settings_mod.set_value(conn, "chat.mode", "accept_edits", source="owner")
    assert sm.plan_setting(conn, "chat.mode", "manual").verdict == "flow", "narrowing the mode asked for permission"
    assert sm.plan_setting(conn, "chat.mode", "auto").verdict == "pause"


def test_every_spend_lever_is_covered_and_the_set_is_not_derived_from_a_group_name(conn):
    """The set is a literal, and this is why."""
    metered = {k for k, s in settings_mod.registry().items()
               if s.group == "budget" and s.kind in ("int", "float")}
    assert metered, "no metered levers found — this test is checking an empty set"
    assert metered <= sm.SPEND_WIDENING, "these meter a run's spend and would flow without a tap"
    for key in sm.SPEND_WIDENING:
        assert key in settings_mod.registry(), f"{key} is guarded and does not exist"


def test_what_asks_first_cannot_be_moved_by_the_model(conn):
    """A check a tool can disable is not a check."""
    for family in ("read", "write", "send", "spend", "shell"):
        assert sm.plan_setting(conn, f"ask.{family}", "deny").verdict == "refuse", family
    assert sm.plan_setting(conn, "assistant.name", "Grace").verdict == "flow"


def test_a_write_says_an_agent_made_it(conn):
    """Provenance, which is the whole permission slip for letting this flow at all."""
    change = sm.plan_setting(conn, "assistant.name", "Grace")
    sm.apply_setting(conn, change)

    # A SECOND CONNECTION, because the first one sees its own uncommitted work.
    other = migrations.connect(conn.execute("PRAGMA database_list").fetchone()["file"])
    row = other.execute(
        "SELECT source FROM settings WHERE key = ?", ("assistant.name",)).fetchone()
    assert row is not None, "the write was never committed — it dies with the connection"
    assert row["source"] == sm.AGENT
    assert sm.AGENT in settings_mod.SOURCES, '`agent` is not a declared source'


def test_a_paused_change_cannot_be_applied_without_the_decision(conn):
    """The guard between planning and writing, which is not belt-and-braces."""
    refused = sm.plan_setting(conn, "caps.metered_budget_usd_per_day", "not a number")
    assert refused.verdict == "refuse"
    with pytest.raises(ValueError):
        sm.apply_setting(conn, refused)
    assert settings_mod.get(conn, "caps.metered_budget_usd_per_day") == 5.0


def test_the_reading_carries_provenance_and_says_what_it_cannot_change(conn):
    """An agent that cannot tell a default from a decision will report one as the other."""
    settings_mod.set_value(conn, "assistant.name", "Grace", source="owner")
    rows = {r["key"]: r for r in sm.read_settings(conn)}

    assert rows["assistant.name"]["source"] == "set"
    # A store-bound lever nobody has touched.
    assert rows["caps.metered_budget_usd_per_day"]["source"] == "default"
    assert rows["caps.metered_budget_usd_per_day"]["needs_approval_to_raise"] is True
    assert rows["assistant.name"]["needs_approval_to_raise"] is False
    assert rows["ask.shell"]["changeable"] is False


def test_the_background_chain_is_the_owner_s_to_set_never_the_model_s(conn, monkeypatch):
    """`models.background` is what background tasks run on while nobody is watching."""
    from core.config import routing as dial_mod
    from core.inference import modelcache

    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(conn.execute(
        "PRAGMA database_list").fetchone()["file"]).rsplit("/", 1)[0])
    modelcache.remember("ollama-local", ["qwen3.8"])

    change = sm.plan_setting(conn, "models.background", ["ollama-local/qwen3.8"])
    assert change.verdict == "refuse"
    assert "background tasks" in change.why and "Settings" in change.why
    with pytest.raises(ValueError):
        sm.apply_setting(conn, change)
    assert dial_mod.current().model_chain("background") == (), "a refused plan wrote nothing"
    assert {r["key"]: r for r in sm.read_settings(conn)}["models.background"]["changeable"] is False

    settings_mod.set_value(conn, "models.background", ["ollama-local/qwen3.8"], source="owner")
    assert dial_mod.current().model_chain("background") == (("ollama-local", "qwen3.8"),)


def test_the_retention_lever_is_the_owner_s_to_set_never_the_model_s(conn):
    """`retention.days` moved to 0 by a tool would hide every later call's words and have the nightly prune
    delete what is kept, which no tap undoes."""
    from core.settings import retention

    change = sm.plan_setting(conn, "retention.days", 0)
    assert change.verdict == "refuse"
    assert "Settings" in change.why and "prune" in change.why
    with pytest.raises(ValueError):
        sm.apply_setting(conn, change)
    assert {r["key"]: r for r in sm.read_settings(conn)}["retention.days"]["changeable"] is False

    settings_mod.set_value(conn, "retention.days", retention.SHORT, source="owner")
    assert retention.days(conn) == retention.SHORT


def test_the_log_window_is_the_owner_s_to_set_never_the_model_s(conn):
    """`retention.logs_days` lowered by a tool would have the nightly prune delete the record of what that tool did. Refused at any value; the owner's own write lands."""
    from core.settings import retention

    for value in (30, 365):
        change = sm.plan_setting(conn, "retention.logs_days", value)
        assert change.verdict == "refuse"
        assert "Settings" in change.why and "prune" in change.why
        with pytest.raises(ValueError):
            sm.apply_setting(conn, change)
    assert {r["key"]: r for r in sm.read_settings(conn)}["retention.logs_days"]["changeable"] is False

    settings_mod.set_value(conn, "retention.logs_days", 30, source="owner")
    assert retention.log_days_strict(conn) == 30


def test_the_push_topic_is_the_owner_s_to_set_never_the_model_s(conn):
    """A tool moving `ntfy.topic` could redirect or silence the chain check's break alert."""
    change = sm.plan_setting(conn, "ntfy.topic", "elsewhere")
    assert change.verdict == "refuse"
    assert "Settings" in change.why
    with pytest.raises(ValueError):
        sm.apply_setting(conn, change)
    assert {r["key"]: r for r in sm.read_settings(conn)}["ntfy.topic"]["changeable"] is False


def test_the_first_run_marker_is_the_owner_s_to_set_never_the_model_s(conn):
    """`setup.state` ends the first-run grace (`core/security/firstrun.py`); a tool moving it would be ending or re-running the owner's steps."""
    change = sm.plan_setting(conn, "setup.state", "new")
    assert change.verdict == "refuse"
    with pytest.raises(ValueError):
        sm.apply_setting(conn, change)
