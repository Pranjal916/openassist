"""The Agents read: principals composed from policy, `job_runs`, `runs` and `events`."""

from __future__ import annotations

import pytest

from core.inference import modelcache
from core.views.reads import agents as agents_mod
from core.views.reads import agents_dict
from core.settings import store as settings_mod
from tests.doubles import fresh_db

NOW = 1_800_000_000_000
POLICY = {
    "jobs": {"curate": {"scope": "curate"}},
    "services": {"sentinel": {}},
}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_ROUTING_OVERLAY", str(tmp_path / "routing-overlay.json"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "agents.db")
    return c


def _run(conn, trace, job, started, status="ok", source=None):
    conn.execute(
        "INSERT INTO runs (trace_id, task, adapter, started_ts, status, ns, tier, job, source)"
        " VALUES (?, 'q', 'x', ?, ?, 'work', 'cheap', ?, ?)", (trace, started, status, job, source))


def _event(conn, trace, ts, tin, tout, cost, purpose=None, model="m1"):
    conn.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, model, tokens_in, tokens_out, "
        "cache_read, cache_write, cost, purpose) VALUES (?, ?, ?, 'model_call', ?, ?, ?, 0, 0, ?, ?)",
        (trace, f"s{ts}", ts, model, tin, tout, cost, purpose))


def _roster(conn, policy=POLICY):
    got = agents_dict(conn, policy, now_ms=NOW, decisions_today=7, chain=None)
    return got, {p["name"]: p for p in got["principals"]}


def test_a_seeded_job_run_is_its_principals_last_run_tokens_and_state(conn):
    today = agents_mod.day_start_ms(NOW)
    conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status, trace_id) "
                 "VALUES ('curate', ?, ?, 'ok', 'jr1')", (today + 1, today + 2))
    conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status, trace_id) "
                 "VALUES ('curate', ?, ?, 'running', 'jr2')", (today + 3, today + 4))
    _run(conn, "jr1", "curate", today + 2)
    _event(conn, "jr1", today + 5, 100, 20, 0.5)
    _event(conn, "jr1", today + 6, 30, 0, 0.25)
    # Yesterday's spend is not today's, and another job's spend is not the curator's.
    _run(conn, "old", "curate", today - 9)
    _event(conn, "old", today - 5, 9_000, 9_000, 9.0)
    _run(conn, "other", "mail", today + 2)
    _event(conn, "other", today + 5, 7_000, 0, 7.0)
    got, by = _roster(conn)

    curator = by["curator"]
    assert curator["last_run"]["ts"] == today + 4 and curator["last_run"]["status"] == "running"
    assert curator["state"] == "working" and by["scheduler"]["state"] == "working"
    assert (curator["tokens_today"], curator["cost_today"]) == (150, 0.75)
    assert curator["scope"] == "curate" and curator["tier"] == "T2"
    assert by["critic"]["state"] == "idle", "a run of another principal must not light this one"
    assert got["door"] == {"routes": ["POST /approvals"], "decisions_today": 7, "chain": None}


def test_a_principal_no_source_names_has_no_card(conn):
    got, by = _roster(conn, {})

    assert set(by) == {"session", "critic"}, 'the curator'
    assert "analyst" in agents_mod.PRINCIPALS and "analyst" not in by, "no `jobs.analyst` row, so no card"
    assert got["count"] == len(got["principals"]) == 2


def test_the_analyst_has_a_card_once_the_policy_mints_it_and_its_run_is_its_last_run(conn):
    today = agents_mod.day_start_ms(NOW)
    policy = {**POLICY, "jobs": {**POLICY["jobs"], "analyst": {"scope": "analyst-read"}},
              "tool_hosts": {"ntfy_post": "ntfy.sh"}}
    conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, status, trace_id) "
                 "VALUES ('analyst', ?, ?, 'ok', 'an1')", (today + 1, today + 2))
    _, by = _roster(conn, policy)

    analyst = by["analyst"]
    assert (analyst["tier"], analyst["kind"], analyst["job"], analyst["scope"]) == ("T2", "job", "analyst", "analyst-read")
    assert analyst["thinks"] is True and analyst["tokens_today"] == 0
    assert analyst["reaches"]["network"] == "ntfy.sh", "the page-out host comes from policy"
    assert (analyst["reaches"]["files"], analyst["reaches"]["door"]) == (
        "audit chain · vault trail · run logs, read-only", None), "what the Phase A job reads; no door route"
    assert analyst["role"] == "Reads every log nightly, flags anomalies, proposes; never acts."
    assert analyst["never"] == "lower a tier · write memory · send"
    assert analyst["last_run"]["status"] == "ok" and analyst["state"] == "idle"
    assert by["curator"]["last_run"] is None, "the analyst's run is not the curator's"
    assert list(by).index("analyst") == list(by).index("scheduler") + 1


def test_the_agents_are_named_in_words_a_person_says_and_no_never_line_has_a_term_of_art(conn):
    by = _job_cards(conn)
    assert [(by[n]["title"]) for n in ("session", "curator", "scheduler", "analyst")] == ["Chat", "Memory tidy-up", "Scheduler", "Nightly check"]
    assert by["curator"]["never"] == "save outside text as a fact without asking"
    for card in by.values():
        assert "tainted" not in card["never"] and "promote" not in card["never"]


def _job_cards(conn):
    policy = {**POLICY, "jobs": {**POLICY["jobs"], "analyst": {"scope": "analyst-read"}}}
    return _roster(conn, policy)[1]


@pytest.mark.parametrize("name", ["curator", "analyst"])
def test_a_job_card_names_no_box_and_runs_in_the_console(conn, name):
    card = _job_cards(conn)[name]

    assert card["box"] is None and card["runs_in"] == "the console, nightly"


@pytest.mark.parametrize("name", ["curator", "analyst"])
def test_a_job_cards_lane_is_the_background_role_not_a_readers_door(conn, name):
    today = agents_mod.day_start_ms(NOW)
    assert _job_cards(conn)[name]["lane"] == "chat", "auto with no local model is the chat models"

    modelcache.remember("ollama-local", ["qwen3.8"])
    settings_mod.set_value(conn, "models.background", ["ollama-local/qwen3.8"])
    assert _job_cards(conn)[name]["lane"] == "local only"

    modelcache.remember("anthropic", ["claude-x"])
    settings_mod.set_value(conn, "models.background", ["anthropic/claude-x"])
    assert _job_cards(conn)[name]["lane"] == "chat"
    job = "curate" if name == "curator" else name
    _run(conn, "jr", job, today + 1)
    _event(conn, "jr", today + 2, 10, 1, 0.1, model="claude-x")
    assert _job_cards(conn)[name]["lane"] == "claude-x", "the model the job last ran on"


def test_the_tier_follows_from_the_kind_by_the_legend(conn):
    _, by = _roster(conn)

    assert {n: p["tier"] for n, p in by.items()} == {
        "session": "T3", "curator": "T2", "scheduler": "T1", "critic": "T5", "sentinel": "T1"}
    assert agents_mod.TIERS["T5"] == "a reviewer" and agents_mod.TIERS["T0"] == "you"
    assert "T4" not in agents_mod.TIERS and {"reader", "promoter"}.isdisjoint(agents_mod.PRINCIPALS), "no box worker is on the page"


def test_a_field_no_source_carries_is_absent_not_invented(conn):
    _, by = _roster(conn)

    assert by["scheduler"]["tokens_today"] is None and by["scheduler"]["cost_today"] is None
    assert by["scheduler"]["scope"] is None
    assert by["scheduler"]["lane"] == "no model" and by["scheduler"]["thinks"] is False


def test_each_principal_carries_the_pages_reach_labels_and_route(conn):
    _, by = _roster(conn)

    assert {n: (p["reaches"]["network"], p["reaches"]["files"], p["reaches"]["door"], p["route"])
            for n, p in by.items() if n != "sentinel"} == {
        "session": ("none", "/workspace rw", "chat · cards", "chat · cards"),
        "curator": ("none", "memory ro · its day note rw", "chat", "chat"),
        "scheduler": ("none", "runs table", "starts jobs", "starts jobs"),
        "critic": ("none", "none", "none", "verdict"),
    }
    sentinel = by["sentinel"]
    assert (sentinel["reaches"]["network"], sentinel["reaches"]["files"]) == ("the edge", "policy ro · audit chain")
    assert sentinel["route"] == sentinel["reaches"]["door"]


def test_the_session_owns_runs_no_job_started_and_the_critic_its_own_events(conn):
    today = agents_mod.day_start_ms(NOW)
    _run(conn, "chat1", None, today + 1)
    _event(conn, "chat1", today + 2, 40, 10, 0.1)
    _event(conn, "chat1", today + 5, 3, 2, 0.02, purpose="critic", model="critic-m")
    _run(conn, "ovh", None, today + 1, source="overhead")
    _event(conn, "ovh", today + 3, 5, 5, 0.01, purpose="critic")
    _run(conn, "jobrun", "curate", today + 1)
    _event(conn, "jobrun", today + 4, 1_000, 0, 1.0)
    _, by = _roster(conn)

    assert (by["session"]["tokens_today"], by["session"]["cost_today"]) == (50, 0.1)
    assert (by["critic"]["tokens_today"], by["critic"]["last_run"]["ts"]) == (15, today + 5)
    assert by["critic"]["lane"] == "critic-m"
    assert by["session"]["last_run"]["ts"] == today + 1
    assert by["session"]["lane"] == "m1"  # the model it ran, never a fixed label


def test_a_chat_on_an_endpoint_declared_free_is_not_priced_on_the_roster_and_the_runs_list_never_local(conn):
    """A declared-free endpoint records $0 and real tokens, as a local model does."""
    from core.views import reads as reads_mod

    today = agents_mod.day_start_ms(NOW)
    _run(conn, "chat1", None, today + 1)
    conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tokens_in, tokens_out, cost, on_machine, status) "
                 "VALUES ('chat1', 's1', ?, 'model_call', 'custom', 'auto', 900, 40, 0.0, 0, 'ok')", (today + 2,))
    _, by = _roster(conn)
    assert (by["session"]["cost_today"], by["session"]["price_today"]) == (0.0, "unpriced")
    assert [(run["trace_id"], run["price"]) for run in reads_mod.list_runs(conn)] == [("chat1", "unpriced")]

    conn.execute("UPDATE events SET on_machine = 1 WHERE trace_id = 'chat1'")
    assert _roster(conn)[1]["session"]["price_today"] == "local"
    assert reads_mod.list_runs(conn)[0]["price"] == "local"


def _card(conn, trace, tool, at, verdict, reason=None):
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "critic_verdict, critic_reason, critic_model) VALUES (?, ?, 'work', ?, 'r', 'x', ?, ?, ?, 'm')",
        (trace, f"sp-{trace}", tool, at, verdict, reason))


def test_the_critics_card_is_scoped_and_its_last_activity_is_its_newest_stored_verdict(conn):
    today = agents_mod.day_start_ms(NOW)
    _card(conn, "a", "bash", today + 1, "challenge", "the target is not in the task")
    _card(conn, "b", "write_file", today + 9, "concur")
    _, by = _roster(conn)

    critic = by["critic"]
    assert critic["scope"] == "task · tool · rule · digest"
    assert critic["last_run"] == {"ts": today + 9, "status": "concur", "what": "write_file", "reason": None}


def test_the_counts_are_summed_from_todays_stored_verdicts_and_an_unreviewed_card_is_not_an_opinion(conn):
    today = agents_mod.day_start_ms(NOW)
    for n, verdict in enumerate(["concur", "concur", "challenge", "unavailable", "unreviewed", None]):
        _card(conn, f"t{n}", "bash", today + 1 + n, verdict)
    _card(conn, "old", "bash", today - 5, "challenge")
    _, by = _roster(conn)

    assert by["critic"]["verdicts"] == {"concur": 2, "challenge": 1}, "yesterday's and unjudged cards are not today's"
    assert by["critic"]["last_run"]["status"] == "unavailable", "an unreviewed card is never the last activity"
    assert all("verdicts" not in p for n, p in by.items() if n != "critic")


def test_control_a_critic_that_judged_nothing_has_zero_counts_and_no_last_activity(conn):
    _, by = _roster(conn)

    assert by["critic"]["verdicts"] == {"concur": 0, "challenge": 0} and by["critic"]["last_run"] is None
