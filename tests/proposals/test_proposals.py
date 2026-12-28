"""Proposals — and the one property that makes weekly self-improvement jobs safe."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.proposals import proposals as P
from tests.doubles import fresh_db


@pytest.fixture(autouse=True)
def _a_kind_that_applies(monkeypatch):
    from tests.doubles import an_appliable_kind

    an_appliable_kind(monkeypatch)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_PROPOSALS_DIR", str(tmp_path / "proposals"))
    c = fresh_db(tmp_path / "t.db")
    return c


def _make(conn, **kw):
    return P.propose(conn, job=kw.pop("job", "curator"), kind=kw.pop("kind", "hygiene"),
                     title=kw.pop("title", "Merge 3 duplicate notes"),
                     body=kw.pop("body", "The three notes below say the same thing."), **kw)


def test_a_proposal_writes_a_document_and_a_row(conn, tmp_path):
    proposal = _make(conn, trace_id="abc123")
    from pathlib import Path

    body = Path(proposal.body_path)
    assert body.exists() and body.parent == tmp_path / "proposals"
    text = body.read_text()
    assert "Merge 3 duplicate notes" in text
    assert "abc123" in text
    assert "nothing has been changed" in text.lower()
    assert proposal.status == P.PENDING and proposal.is_new


def test_the_document_never_freezes_a_status_the_db_can_move_past(conn):
    """The document used to write `- **status:** pending — nothing has been changed…` into itself at propose time."""
    proposal = _make(conn)
    text = P.body_of(proposal)
    assert "**status:**" not in text, "the document still writes a status bullet the DB can no longer keep true"
    assert "pending" not in text.lower(), 'the document still claims a status word — the DB owns status'
    assert "nothing has been changed" in text.lower(), 'the disclosure itself was supposed to survive this rewrite'
    assert "separate act" in text.lower()


def test_the_same_open_finding_is_not_raised_twice(conn):
    """A weekly job that re-proposes the same thing every week trains you to skim past all of them."""
    fp = P.fingerprint_of("duplicate-cluster", "work/meeting-notes")
    first = _make(conn, fingerprint=fp)
    second = _make(conn, fingerprint=fp, title="Merge 3 duplicate notes (again)")
    assert second.id == first.id
    assert second.is_new is False
    assert conn.execute("SELECT COUNT(*) c FROM proposals").fetchone()["c"] == 1


def test_a_finding_can_recur_after_it_has_been_decided(conn):
    """The dedupe is on OPEN proposals only."""
    fp = P.fingerprint_of("stale-fact", "work/2024-plan")
    first = _make(conn, fingerprint=fp)
    P.reject(conn, first.id, note="not stale, still current")
    again = _make(conn, fingerprint=fp)
    assert again.id != first.id and again.is_new


def test_fingerprints_ignore_case_and_surrounding_space(conn):
    assert P.fingerprint_of(" Work/Notes ", "DUPLICATE") == P.fingerprint_of("work/notes", "duplicate")


def test_two_proposals_with_the_same_title_get_different_documents(conn):
    a, b = _make(conn), _make(conn)
    assert a.body_path != b.body_path


def test_a_job_cannot_accept_its_own_proposal(conn):
    """The load-bearing test in this file."""
    proposal = _make(conn, job="security")
    with P.unattended("security"):
        with pytest.raises(P.NotAuthorised, match="security"):
            P.accept(conn, proposal.id)
        with pytest.raises(P.NotAuthorised):
            P.reject(conn, proposal.id)
    assert P.get(conn, proposal.id).status == P.PENDING


def test_the_unattended_mark_is_scoped_and_restored(conn):
    assert P.current_job() == ""
    with P.unattended("curator"):
        assert P.current_job() == "curator"
        with P.unattended("nested"):
            assert P.current_job() == "nested"
        assert P.current_job() == "curator"
    assert P.current_job() == ""


def test_the_mark_is_restored_even_when_the_job_raises(conn):
    with pytest.raises(RuntimeError):
        with P.unattended("curator"):
            raise RuntimeError("the job died")
    assert P.current_job() == ""
    P.accept(conn, _make(conn).id)   # would raise if the mark leaked


def test_only_a_human_may_decide(conn):
    proposal = _make(conn)
    with pytest.raises(P.NotAuthorised):
        P.accept(conn, proposal.id, by="optimizer")
    assert P.accept(conn, proposal.id, by=P.HUMAN).status == P.ACCEPTED


def test_a_decided_proposal_cannot_be_re_decided(conn):
    proposal = _make(conn)
    P.accept(conn, proposal.id)
    with pytest.raises(ValueError, match="already accepted"):
        P.reject(conn, proposal.id)


def test_deciding_records_who_and_when(conn):
    decided = P.accept(conn, _make(conn).id, note="agreed, merge them")
    assert decided.decided_by == P.HUMAN
    assert decided.decided_ms and decided.note == "agreed, merge them"


def test_accepting_records_a_decision_and_changes_nothing_else(conn, tmp_path):
    """Accept is not apply."""
    from pathlib import Path

    proposal = _make(conn)
    before = Path(proposal.body_path).read_text()
    P.accept(conn, proposal.id)
    assert Path(proposal.body_path).read_text() == before


def test_deciding_something_that_does_not_exist_is_a_lookup_error(conn):
    with pytest.raises(LookupError):
        P.accept(conn, 9999)


def test_pending_and_recent_are_ordered_and_filtered(conn):
    old = _make(conn, title="first")
    # Accepted BEFORE the second is raised: `curator` is a refresher now, and a second
    # pending curator row would supersede the first — this test's subject is ordering.
    P.accept(conn, old.id)
    _make(conn, title="second")
    assert [p.title for p in P.pending(conn)] == ["second"]
    assert [p.title for p in P.recent(conn)] == ["second", "first"]


def test_a_missing_document_degrades_instead_of_raising(conn):
    """Successor to the version that asserted the errno text WAS the body."""
    from pathlib import Path

    proposal = _make(conn)
    assert P.has_body(proposal)

    Path(proposal.body_path).unlink()
    assert P.body_of(proposal) == "", "the filesystem's error is standing in for a document again"
    assert not P.has_body(proposal)


def test_a_proposal_whose_subject_is_gone_closes_itself(conn):
    """Nothing has ever expired a proposal, so the queue could only grow."""
    from pathlib import Path

    # `security` deliberately: `curator` became a refresher on 28 Aug, so a second curator row would supersede
    # `alive` and this test would be probing the refresh rule instead of the reaper.
    alive = _make(conn, title="still readable", job="security", kind="security",
                  fingerprint="sec-alive")
    dead = _make(conn, title="its document is gone", job="security", kind="security",
                 fingerprint="sec-dead")
    Path(dead.body_path).unlink()

    closed = P.reap(conn)

    assert closed == [dead.id]
    assert P.get(conn, dead.id).status == "dismissed"
    assert P.get(conn, dead.id).resolved_by == "reaper", (
        "a row closed because its subject vanished must be distinguishable in the record "
        "from one a human dismissed on its merits")
    assert P.get(conn, alive.id).status == "pending"
    assert P.reap(conn) == [], "the reaper is not idempotent"


def test_the_reaper_never_touches_a_decision_a_person_made(conn):
    """It shipped selecting ACCEPTED as well as PENDING."""
    from pathlib import Path

    accepted = _make(conn, title="the owner said yes to this")
    P.accept(conn, accepted.id, by="human")
    Path(accepted.body_path).unlink()

    assert P.reap(conn) == [], 'the reaper closed a proposal the owner had accepted, because its document went missing'
    still = P.get(conn, accepted.id)
    assert still.status == "accepted", f"the owner's decision became {still.status!r}"
    assert still.resolved_by != "reaper"


def test_a_document_is_looked_for_where_it_is_not_where_the_caller_is_standing(conn,
                                                                              tmp_path,
                                                                              monkeypatch):
    """Rows written before the data directory left the checkout stored their body as a RELATIVE
    `data/proposals/<name>.md`, and `is_file()` resolves that against whatever directory the serving process
    happens to occupy."""
    from core import datadir

    root = tmp_path / "datadir"
    (root / "proposals").mkdir(parents=True)
    document = root / "proposals" / "an-old-row.md"
    document.write_text("# still perfectly readable\n", encoding="utf-8")
    monkeypatch.setattr(datadir, "data_root", lambda: root)

    old = _make(conn, title="written before the move")
    conn.execute("UPDATE proposals SET body_path = ? WHERE id = ?",
                 ("data/proposals/an-old-row.md", old.id))
    conn.commit()
    row = P.get(conn, old.id)

    # The premise: the stored path is the one that used to work, and does not any more.
    assert not Path(row.body_path).is_absolute()
    assert not Path(row.body_path).is_file(), 'this test cannot show anything'

    assert P.has_body(row), 'the document is on disk and the product cannot find it'
    assert "still perfectly readable" in P.body_of(row)
    assert P.reap(conn) == [], "the reaper closed a proposal whose document exists"


def test_the_reaper_is_not_a_job_deciding_a_proposal(conn):
    """`dismiss` refuses a non-human caller because dismissing is a judgement about CONTENT."""
    from pathlib import Path

    dead = _make(conn, title="gone")
    Path(dead.body_path).unlink()
    with P.unattended("hygiene"):
        assert P.reap(conn) == [dead.id]


def test_tonights_finding_replaces_last_nights_undecided_one(conn):
    """The proposal flood, at its source."""
    first = P.propose(conn, job="hygiene", kind="brain_dedupe", title="2 pairs",
                      body="a", fingerprint="night-1")
    second = P.propose(conn, job="hygiene", kind="brain_dedupe", title="3 pairs",
                       body="b", fingerprint="night-2")

    assert P.get(conn, first.id).status == "superseded"
    assert P.get(conn, first.id).resolved_by == "proposal:refresh"
    assert P.get(conn, second.id).status == "pending"
    assert len([p for p in P.recent(conn) if p.status == "pending"]) == 1


def test_a_decision_a_person_made_is_never_superseded_by_a_job(conn):
    """The whole safety of the rule above."""
    decided = P.propose(conn, job="hygiene", kind="brain_dedupe", title="2 pairs",
                        body="a", fingerprint="night-1")
    P.accept(conn, decided.id)

    P.propose(conn, job="hygiene", kind="brain_dedupe", title="3 pairs",
              body="b", fingerprint="night-2")

    assert P.get(conn, decided.id).status == "accepted", "a job erased a human's decision"


def test_a_job_that_raises_different_findings_each_run_keeps_accumulating(conn):
    """The narrowing that makes the rule safe in the other direction."""
    first = P.propose(conn, job="security", kind="security", title="CVE-1", body="a",
                      fingerprint="cve-1")
    P.propose(conn, job="security", kind="security", title="CVE-2", body="b",
              fingerprint="cve-2")
    assert P.get(conn, first.id).status == "pending"


# Two stale onboarding rows sat on the home page as "waiting on you" with Apply as their only verb; Apply
# refused them (correctly) and the owner concluded their brain had never been onboarded.

def test_a_human_can_dismiss_a_pending_proposal(conn):
    proposal = _make(conn)
    gone = P.dismiss(conn, proposal.id, note="not needed any more")
    assert gone.status == P.DISMISSED
    assert gone.resolved_ms and gone.resolved_by == P.HUMAN
    assert gone.note == "not needed any more"


def test_dismissing_an_accepted_but_unapplied_proposal_closes_it(conn):
    """The zombie case itself: accepted, appliable, never carried out."""
    proposal = _make(conn, kind="namespace-map", job="onboard")
    P.accept(conn, proposal.id)
    gone = P.dismiss(conn, proposal.id)
    assert gone.status == P.DISMISSED
    assert P.get(conn, proposal.id).status == P.DISMISSED


def test_dismissal_is_not_a_decision(conn):
    """The audit distinction the fifth status exists for."""
    gone = P.dismiss(conn, _make(conn).id)
    assert gone.decided_ms is None and gone.decided_by is None
    assert gone.resolved_ms is not None and gone.resolved_by == P.HUMAN


def test_a_job_cannot_dismiss(conn):
    """Same property as accept: a job that could sweep the queue clean would be deciding what the owner never sees."""
    proposal = _make(conn, job="curator")
    with P.unattended("curator"):
        with pytest.raises(P.NotAuthorised, match="curator"):
            P.dismiss(conn, proposal.id)
    assert P.get(conn, proposal.id).status == P.PENDING


def test_only_a_human_may_dismiss(conn):
    proposal = _make(conn)
    with pytest.raises(P.NotAuthorised):
        P.dismiss(conn, proposal.id, by="optimizer")
    assert P.get(conn, proposal.id).status == P.PENDING


def test_an_applied_proposal_cannot_be_dismissed(conn):
    """Applied is history, and history does not get dismissed."""
    proposal = _make(conn, kind="namespace-map", job="onboard")
    P.accept(conn, proposal.id)
    P.mark_applied(conn, proposal.id)
    with pytest.raises(P.NotApplied, match="history"):
        P.dismiss(conn, proposal.id)
    assert P.get(conn, proposal.id).status == P.ACCEPTED


def test_a_terminal_proposal_cannot_be_dismissed(conn):
    rejected = _make(conn)
    P.reject(conn, rejected.id)
    with pytest.raises(ValueError, match="already rejected"):
        P.dismiss(conn, rejected.id)
    once = _make(conn, title="dismiss me twice")
    P.dismiss(conn, once.id)
    with pytest.raises(ValueError, match="already dismissed"):
        P.dismiss(conn, once.id)


def test_dismissing_a_missing_proposal_is_a_lookup_error(conn):
    with pytest.raises(LookupError):
        P.dismiss(conn, 9999)


def _map_proposal(conn, *, title, root=None):
    kw = {"job": "onboard", "kind": "namespace-map", "title": title}
    if root is not None:
        kw["payload"] = {"root": root}
    return _make(conn, **kw)


def test_applying_a_mapping_supersedes_its_undone_family(conn):
    """Before this hook, applying one proposal left an older one sitting accepted-and-unapplied forever."""
    old = _map_proposal(conn, title="old map, no payload")           # pre-Phase 8b shape
    pending = _map_proposal(conn, title="newer map, same vault", root="/vault/a")
    winner = _map_proposal(conn, title="the applied map", root="/vault/a")
    P.accept(conn, old.id)
    P.accept(conn, winner.id)
    P.mark_applied(conn, winner.id)

    assert P.get(conn, old.id).status == P.SUPERSEDED
    assert P.get(conn, old.id).resolved_by == f"proposal:{winner.id}"
    assert P.get(conn, pending.id).status == P.SUPERSEDED
    assert P.get(conn, winner.id).status == P.ACCEPTED
    assert P.get(conn, winner.id).applied_ms


def test_supersede_never_crosses_root_kind_or_the_decided(conn):
    """The three scopes, each proved by a survivor: another vault's live mapping."""
    other_vault = _map_proposal(conn, title="second vault", root="/vault/b")
    advisory = _make(conn, job="onboard", kind="hygiene", title="advisory from same job")
    rejected = _map_proposal(conn, title="already rejected", root="/vault/a")
    P.reject(conn, rejected.id)

    winner = _map_proposal(conn, title="the applied map", root="/vault/a")
    P.accept(conn, winner.id)
    P.mark_applied(conn, winner.id)

    assert P.get(conn, other_vault.id).status == P.PENDING
    assert P.get(conn, advisory.id).status == P.PENDING
    assert P.get(conn, rejected.id).status == P.REJECTED
    assert P.get(conn, rejected.id).resolved_by is None


def test_superseding_leaves_the_decided_columns_alone(conn):
    loser = _map_proposal(conn, title="accepted then outrun", root="/vault/a")
    P.accept(conn, loser.id, note="yes do this")
    winner = _map_proposal(conn, title="the one that ran", root="/vault/a")
    P.accept(conn, winner.id)
    P.mark_applied(conn, winner.id)

    after = P.get(conn, loser.id)
    assert after.status == P.SUPERSEDED
    assert after.decided_by == P.HUMAN and after.note == "yes do this"
    assert after.resolved_by == f"proposal:{winner.id}"


# The backfill meets two different database shapes, and these fixtures reproduce BOTH —
# plus the decoys that had to survive.

def _db_before_019(tmp_path, monkeypatch):
    from core.db import migrate as M

    real = M.discover
    monkeypatch.setattr(M, "discover", lambda: [m for m in real() if m[0] <= 18])
    c = M.connect(tmp_path / "backfill.db")
    M.migrate(c)
    monkeypatch.setattr(M, "discover", real)
    return c


def _insert(conn, id, *, status, job="onboard", kind="namespace-map", applied=False,
            payload=None, title="a proposal"):
    conn.execute(
        "INSERT INTO proposals (id, created_ms, job, kind, title, body_path, status, "
        "applied_ms, payload) VALUES (?,?,?,?,?,?,?,?,?)",
        (id, 1000 * id, job, kind, title, f"/tmp/{id}.md", status,
         2000 * id if applied else None, payload))
    conn.commit()


def test_migration_019_retires_the_fulfilled_family(tmp_path, monkeypatch):
    """Shape A: #1 (accepted, no payload) and #3 (accepted, store root) beside #2, the applied one."""
    conn = _db_before_019(tmp_path, monkeypatch)
    _insert(conn, 1, status="accepted")                                   # pre-Phase 8b relic
    _insert(conn, 2, status="accepted", applied=True,
            payload='{"root": "/vault/real"}')                            # the real onboarding
    _insert(conn, 3, status="accepted", payload='{"root": "/store"}')     # self-ingest zombie
    _insert(conn, 4, status="pending")                                    # decoy: undecided
    _insert(conn, 5, status="accepted", kind="hygiene", job="curator")    # decoy: advisory

    from core.db import migrate as M
    assert 19 in M.migrate(conn)

    a, b, c = (P.get(conn, i) for i in (1, 2, 3))
    assert a.status == P.SUPERSEDED and a.resolved_by == "proposal:2"
    assert c.status == P.SUPERSEDED and c.resolved_by == "proposal:2"
    assert b.status == P.ACCEPTED and b.applied_ms and b.resolved_by is None
    assert P.get(conn, 4).status == P.PENDING
    assert P.get(conn, 5).status == P.ACCEPTED and P.get(conn, 5).resolved_by is None


def test_migration_019_retires_the_unresolvable_map(tmp_path, monkeypatch):
    """Shape B: one isolated accepted namespace-map with no payload and NO applied sibling."""
    conn = _db_before_019(tmp_path, monkeypatch)
    _insert(conn, 1, status="accepted", job="promote", kind="prompt")     # advisory accepted
    _insert(conn, 4, status="accepted")                                   # the zombie
    _insert(conn, 6, status="accepted", job="release", kind="release", applied=True,
            payload='{"version": "v0.8.0"}')
    _insert(conn, 7, status="rejected", job="release", kind="release")
    _insert(conn, 10, status="accepted", job="release", kind="release",
            payload='{"version": "v0.9.3"}')
    _insert(conn, 11, status="accepted", payload='not json at all')       # malformed payload

    from core.db import migrate as M
    assert 19 in M.migrate(conn)

    zombie = P.get(conn, 4)
    assert zombie.status == P.SUPERSEDED
    assert zombie.resolved_by.startswith("migration:019")
    # The malformed payload lands in the same clause — json_valid guards the extract.
    assert P.get(conn, 11).status == P.SUPERSEDED
    assert P.get(conn, 1).status == P.ACCEPTED
    assert P.get(conn, 6).status == P.ACCEPTED and P.get(conn, 6).applied_ms
    assert P.get(conn, 7).status == P.REJECTED
    # A release relic is accepted-and-unapplied too, but its kind was frozen out of the
    # backfill: 019 retires namespace maps it can prove dead, nothing else.
    assert P.get(conn, 10).status == P.ACCEPTED and P.get(conn, 10).resolved_by is None


def test_migration_019_is_idempotent_on_the_backfilled_rows(tmp_path, monkeypatch):
    conn = _db_before_019(tmp_path, monkeypatch)
    _insert(conn, 1, status="accepted")
    from core.db import migrate as M
    M.migrate(conn)
    first = P.get(conn, 1)
    assert M.migrate(conn) == []
    again = P.get(conn, 1)
    assert (again.status, again.resolved_ms, again.resolved_by) == \
           (first.status, first.resolved_ms, first.resolved_by)


def test_a_new_weekly_report_retires_the_undecided_old_one(conn):
    """The weekly restaters — curator and optimizer — raise one report per run, fingerprinted as a set."""
    first = P.propose(conn, job="optimizer", kind="routing", title="week 1",
                      body="the old truth", fingerprint="opt-w1")
    P.propose(conn, job="optimizer", kind="routing", title="week 2",
              body="the new truth", fingerprint="opt-w2")

    old = P.get(conn, first.id)
    assert old.status == "superseded"
    assert old.resolved_by == "proposal:refresh"

    decided = P.propose(conn, job="curator", kind="hygiene", title="report a",
                        body="x", fingerprint="cur-a")
    P.accept(conn, decided.id, by=P.HUMAN)
    P.propose(conn, job="curator", kind="hygiene", title="report b",
              body="y", fingerprint="cur-b")
    assert P.get(conn, decided.id).status == "accepted", 'the refresh touched a decision a person made'
