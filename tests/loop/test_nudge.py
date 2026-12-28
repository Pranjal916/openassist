"""Reaching the owner off the page — the judgement about when to, and the record of it."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest

from core.agent.loop import nudge as nudge_mod
from core.agent.loop import nudge_receipt as receipt_mod


def test_quiet_hours_wrap_midnight():
    """The obvious spelling — `QUIET_FROM <= hour < QUIET_UNTIL` — is EMPTY for 22..7."""
    quiet = [h for h in range(24) if nudge_mod.in_quiet_hours(datetime(2026, 8, 27, h))]
    assert quiet == [0, 1, 2, 3, 4, 5, 6, 22, 23], quiet
    assert not nudge_mod.in_quiet_hours(datetime(2026, 8, 27, 7)), '07:00 must be awake — it is when the briefing fires'


def test_a_run_that_stops_to_ask_says_so_out_loud(db, monkeypatch):
    """A pause is the definition of blocked-on-the-owner."""
    from core.agent.loop import run as run_mod
    from core.types import now_ms

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(nudge_mod, "send",
                        lambda conn, title, body, subtitle="", force=False:
                        sent.append((title, body, subtitle)) or nudge_mod.receipt_mod.NO_CHANNEL)
    with db:
        db.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
                   "requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
                   ("t-park", "s1", "work", "Bash", "irreversible-needs-approval",
                    "irreversible", now_ms(), "rm -rf ./notes"))

    status, output = run_mod.park_if_paused(db, "t-park", "ok", "about to tidy up")
    assert status == "needs_approval" and "card shows the exact action" in output

    # The nudge is NOT `park_if_paused`'s job — it fires where the outcome becomes public
    # (`runbus.launch`, and `resume` for a second pause), which is what keeps the widest
    # module in the tree off the fan-out ratchet. This drives that function directly.
    assert nudge_mod.about_pause(db, "t-park") == nudge_mod.receipt_mod.NO_CHANNEL
    assert len(sent) == 1, f"a parked run said nothing: {sent}"
    _title, body, _sub = sent[0]
    assert "Bash" in body, f"the nudge did not name the tool it is holding: {body}"


def test_every_nudge_outcome_leaves_a_row_that_names_it(db, monkeypatch):
    """Every reason this build can reach, forced once each, each leaving exactly one `nudge_attempt` row."""
    # no_channel — the hour allows it, there is something to say, and nothing carries it
    monkeypatch.setattr(nudge_mod, "in_quiet_hours", lambda *a, **k: False)
    assert nudge_mod.send(db, "t", "body one") == receipt_mod.NO_CHANNEL

    # quiet_hours
    monkeypatch.setattr(nudge_mod, "in_quiet_hours", lambda *a, **k: True)
    assert nudge_mod.send(db, "t", "body two") == receipt_mod.QUIET_HOURS
    monkeypatch.setattr(nudge_mod, "in_quiet_hours", lambda *a, **k: False)

    # nothing_of_theirs — a caller with an empty body has, by definition, nothing to say, and
    # `send` folds that into this reason rather than inventing a fifth.
    assert nudge_mod.send(db, "t", "   ") == receipt_mod.NOTHING_OF_THEIRS

    rows = dict(db.execute(
        "SELECT reason, COUNT(*) FROM nudge_attempt GROUP BY reason").fetchall())
    assert rows == {
        receipt_mod.NO_CHANNEL: 1, receipt_mod.QUIET_HOURS: 1,
        receipt_mod.NOTHING_OF_THEIRS: 1,
    }, f"one row per attempt, one attempt per reason: {rows}"


def test_the_channel_that_reached_a_mac_is_not_reachable_from_here(db, monkeypatch):
    """ANTI-REGRESSION, and it is cheap because the failure would be silent."""
    import core.agent.loop.nudge as module

    assert not hasattr(module, "_deliver"), "a delivery path came back without a channel"
    assert not hasattr(module, "hostd_client"), 'the nudge module reaches for the credentials client again'
    monkeypatch.setattr(nudge_mod, "in_quiet_hours", lambda *a, **k: False)
    assert nudge_mod.send(db, "t", "something for the owner") == receipt_mod.NO_CHANNEL


def test_a_pause_with_no_approval_behind_it_still_speaks(db, monkeypatch):
    """The gap that sat there from the start."""
    from core.types import now_ms

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(nudge_mod, "send",
                        lambda conn, title, body, subtitle="", force=False:
                        sent.append((title, body, subtitle)) or nudge_mod.receipt_mod.NO_CHANNEL)
    with db:
        db.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("t-spec", "tidy the notes", "work", "cheap", "ollama", now_ms(), "needs_spec",
             "Here is what I understood. Send it, change it, or say what is wrong."))

    assert nudge_mod.about_pause(db, "t-spec") == nudge_mod.receipt_mod.NO_CHANNEL
    assert len(sent) == 1, f"a held plan said nothing: {sent}"
    _title, body, subtitle = sent[0]
    assert "confirm what it understood" in body
    assert subtitle.startswith("Here is what I understood"), "the run's own held sentence is the subtitle"


def test_a_run_that_simply_finished_is_still_nothing_of_theirs(db, monkeypatch):
    """The other direction, and it is what keeps the fix above from being a firehose."""
    from core.types import now_ms

    monkeypatch.setattr(nudge_mod, "send",
                        lambda *a, **k: pytest.fail("a finished run must not nudge"))
    with db:
        db.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
            "VALUES (?,?,?,?,?,?,?)",
            ("t-done", "tidy the notes", "work", "cheap", "ollama", now_ms(), "ok"))
    assert nudge_mod.about_pause(db, "t-done") == nudge_mod.receipt_mod.NOTHING_OF_THEIRS


def test_every_paused_status_has_a_sentence():
    """A fifth pause added to `PAUSED_STATUSES` must arrive here as a red test rather than as silence on the owner's phone."""
    from core.runs import inflight

    assert set(inflight.PAUSED_STATUSES) == set(nudge_mod._PAUSE_SAYS)


def test_the_067_header_enumerates_the_live_reasons():
    """The 067 header promises its enumerated reasons are `REASONS`; when the set moved."""
    schema = (Path(receipt_mod.__file__).resolve().parents[2]
              / "db" / "schema" / "067_nudge_attempt.sql")
    header = schema.read_text(encoding="utf-8").split("CREATE TABLE", 1)[0]
    flat = " ".join(re.sub(r"^-- ?", "", line) for line in header.splitlines())
    match = re.search(r"::REASONS` — (.*?) — asserted", flat)
    assert match, "the 067 header must enumerate the REASONS it cites"
    assert tuple(part.strip() for part in match.group(1).split(",")) == receipt_mod.REASONS


def test_a_tool_less_approval_does_not_name_none(db, monkeypatch):
    """`approvals.tool` is nullable (`003_approvals.sql:23`)."""
    from core.types import now_ms

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(nudge_mod, "send",
                        lambda conn, title, body, subtitle="", force=False:
                        sent.append((title, body, subtitle)) or nudge_mod.receipt_mod.NO_CHANNEL)
    with db:
        db.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
                   "requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
                   ("t-notool", "s1", "work", None, "irreversible-needs-approval",
                    "irreversible", now_ms(), "digest"))
    assert nudge_mod.about_pause(db, "t-notool") == nudge_mod.receipt_mod.NO_CHANNEL
    assert len(sent) == 1, f"a tool-less approval said nothing: {sent}"
    _title, body, _sub = sent[0]
    assert "this tool needs your approval before it can run." in body, f'the nudge named None as the tool: {body!r}'
    assert "None" not in body, f"the nudge body still names None: {body!r}"
