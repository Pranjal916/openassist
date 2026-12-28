"""A badge equals the surface it leads to."""

from __future__ import annotations

import re
from pathlib import Path

from core.views.surfaces import activity as activity
from core.security import approvals as audit
from core.proposals import proposals as proposals_mod
from core.types import now_ms
import pytest


@pytest.fixture(autouse=True)
def _a_kind_that_applies(monkeypatch):
    from tests.doubles import an_appliable_kind

    an_appliable_kind(monkeypatch)


REPO = Path(__file__).resolve().parents[2]

# The parts of needs_you, as the bell panel labels them.
NEEDS_YOU_PARTS = ("approvals", "proposals", "unapplied")

# The states a human must act on — the panel-side vocabulary of needs_you. running, stalled and queued are the
# machine's business and excluded on purpose, and `failed` left with the ruling above: it is still on the
# panel, still dismissible, still counted as unseen news — it is no longer counted as a debt.
NEEDS_YOU_STATES = {"waiting", "proposed", "unapplied"}


def _pending_approval(db, trace="trace-waiting"):
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace, "irreversible thing", "work", "cheap", "test", now_ms(),
         "needs_approval"))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace, f"span-{trace}", "work", "Bash", "irreversible-needs-approval", "irreversible", now_ms()))
    db.commit()


def _failed_operation(db):
    now = now_ms()
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, done, "
        "updated_ms) VALUES (?,?,?,?,?,?,?)",
        ("release", "Promoting", now - 1000, now, "failed", 0, now))
    db.commit()


def test_needs_you_equals_the_actionable_items_the_panel_lists(db):
    """One of each component, plus decoys that must not count: a stale approval whose run ended, a decided approval."""
    _pending_approval(db)                                        # waiting
    proposals_mod.propose(db, job="t", kind="namespace-map", title="pending one",
                          body="b")                              # proposed
    accepted = proposals_mod.propose(db, job="t", kind="namespace-map",
                                     title="accepted, never applied", body="b")
    proposals_mod.accept(db, accepted.id)                        # unapplied
    _failed_operation(db)                                        # failed

    # Decoys. A stale approval: undecided, but its run went on and ended.
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-stale", "t", "work", "cheap", "test", now_ms(), "ok"))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-stale", "span-stale", "work", "Bash", "irreversible-needs-approval", "moot", now_ms()))
    # A decided approval on a live run.
    _pending_approval(db, trace="trace-decided")
    db.execute("UPDATE approvals SET decided_at = ?, decision = 'approved' "
               "WHERE trace_id = 'trace-decided'", (now_ms(),))
    # Work merely in flight.
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-busy", "t", "work", "cheap", "test", now_ms(), "running"))
    # Three exits, none of which is anyone's work: a dismissed proposal, a superseded one, and a finished
    # operation's receipt.
    dismissed = proposals_mod.propose(db, job="t", kind="namespace-map",
                                      title="dismissed one", body="b")
    proposals_mod.dismiss(db, dismissed.id)
    superseded = proposals_mod.propose(db, job="t", kind="namespace-map",
                                       title="superseded one", body="b")
    db.execute("UPDATE proposals SET status = 'superseded', resolved_ms = ?, "
               "resolved_by = 'proposal:999' WHERE id = ?", (now_ms(), superseded.id))
    now = now_ms()
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, ended_ms, status, done, "
        "updated_ms) VALUES (?,?,?,?,?,?,?)",
        ("ingest", "Ingested fine", now - 1000, now, "ok", 3, now))
    db.commit()

    counts = activity.counts(db)
    snapshot = activity.snapshot(db)
    actionable = [i for i in snapshot["items"] if i["state"] in NEEDS_YOU_STATES]

    # Whatever the badge counts, the panel lists: one of each seeded component.
    assert counts["needs_you"] == 3
    assert counts["needs_you"] == len(actionable), (
        f"the badge promises {counts['needs_you']} and the panel lists "
        f"{len(actionable)}: {[i['state'] for i in actionable]}")


def test_the_approvals_component_equals_the_approvals_pages_own_rows(db):
    """The tile component and the destination page must count with the same predicate — they did."""
    _pending_approval(db)
    _pending_approval(db, trace="trace-second")
    # The stale decoy again — excluded by BOTH sides or the pin is vacuous.
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-stale", "t", "work", "cheap", "test", now_ms(), "ok"))
    db.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-stale", "span-stale", "work", "Bash", "irreversible-needs-approval", "moot", now_ms()))
    db.commit()

    assert activity.counts(db)["approvals"] == len(audit.pending_approvals(db)) == 2


def test_needs_you_is_composed_of_exactly_the_parts_the_bell_labels():
    """The composition itself, read out of the source line that computes it."""
    src = (REPO / "core" / "views" / "surfaces" / "activity" / "counts.py").read_text(encoding="utf-8")
    match = re.search(r'out\["needs_you"\]\s*=\s*(\(.*?\)|.+)', src, re.S)
    assert match, "counts.py no longer computes needs_you in one statement — re-point this pin"
    terms = re.findall(r'out\["(\w+)"\]', match.group(1))
    assert sorted(terms) == sorted(NEEDS_YOU_PARTS), f'needs_you now sums {sorted(terms)} but the bell panel'
    assert len(terms) == len(set(terms)), f"needs_you counts a part twice: {terms}"


def test_the_needs_you_arithmetic_holds_while_every_other_count_is_nonzero(db):
    """The behavioural half of the composition pin: the three parts, each seeded to a distinct count."""
    _pending_approval(db)                                              # approvals = 1
    proposals_mod.propose(db, job="t", kind="namespace-map", title="p1", body="b")
    proposals_mod.propose(db, job="t", kind="namespace-map", title="p2", body="b")
    accepted = proposals_mod.propose(db, job="t", kind="namespace-map",
                                     title="a1", body="b")
    proposals_mod.accept(db, accepted.id)                              # unapplied = 1
    _failed_operation(db)                                              # failed = 1
    now = now_ms()
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-busy-run", "t", "work", "cheap", "test", now, "running"))
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, status, done, updated_ms) "
        "VALUES (?,?,?,?,?,?)", ("ingest", "Ingesting", now, "running", 0, now))
    db.execute(
        "INSERT INTO job_runs (job, scheduled_for, status) VALUES (?,?,?)",
        ("briefing", now, "queued"))
    db.commit()

    counts = activity.counts(db)
    for busy in ("running", "operations", "jobs"):
        assert counts[busy] >= 1, f"the {busy} decoy failed to seed — the pin is vacuous"
    assert (counts["approvals"], counts["proposals"], counts["unapplied"], counts["failed"]) == (1, 2, 1, 1)
    assert "connectors" not in counts
    assert counts["needs_you"] == sum(counts[p] for p in NEEDS_YOU_PARTS) == 4, (
        f"needs_you is {counts['needs_you']} but the labelled parts sum to "
        f"{sum(counts[p] for p in NEEDS_YOU_PARTS)} — the badge is counting something "
        f"no surface can show, or dropping something a surface still names")
