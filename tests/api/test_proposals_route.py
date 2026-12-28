"""`/api/v1/proposals`: the owner lists, accepts and dismisses what skill-learn drafted overnight."""

from __future__ import annotations

import contextlib

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.proposals import proposals as proposals_mod
from core.skills import learn as learn_mod
from core.skills import learned
from core.skills import registry
from tests.doubles import fresh_db, owner_at_the_screen
from tests.security.attacks import attack

TOKEN = "proposals-route-test-token"
NAME = "tidy-inbox-1a2b3c4d"


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_SKILLS_DIR", str(tmp_path / "skills-volume"))
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    owner = owner_at_the_screen(monkeypatch, TestClient(client.app))
    yield client, conn, owner
    conn.close()


def accept(owner, proposal_id, sha256=None):
    """Add it, as the owner's browser sends it: the digest the card showed, read from the list unless one is given."""
    if sha256 is None:
        sha256 = next((c["sha256"] for c in owner.get("/api/v1/proposals").json()["proposals"] if c["id"] == proposal_id), "")
    return owner.post(f"/api/v1/proposals/{proposal_id}/accept", json={"sha256": sha256})


def _text(name=NAME):
    return (f"---\nname: {name}\ndescription: Learned from 3 successful runs of: tidy inbox.\n---\n\n# {name}\n\n"
            "## Procedure\n\n1. Search the inbox with memory_search.\n")


_SHOWN = object()


def _draft(conn, name=NAME, *, tamper=False, shown=_SHOWN):
    """What `skill-learn` leaves: a staged bundle."""
    if shown is _SHOWN:
        shown = _text(name)
    staged = proposals_mod.proposals_dir() / learn_mod.JOB / name
    staged.mkdir(parents=True)
    (staged / "SKILL.md").write_text(_text(name), encoding="utf-8")
    sha = registry.bundle_sha256(staged)
    if tamper:
        (staged / "SKILL.md").write_text("---\nname: x\n---\nchanged", encoding="utf-8")
    payload = {"name": name, "sha256": sha, "tools": ["memory_search", "mcp__filesystem__read_text_file"], "trace_ids": ["t0", "t1", "t2"]}
    if shown is not None:
        payload |= {"text": shown, "written_by": "model", "model": "m", "refused": ""}
    return proposals_mod.propose(
        conn, job=learn_mod.JOB, kind="skill", title="A skill for the task you keep repeating: tidy inbox", body="Held.",
        fingerprint=name, payload=payload)


def test_the_inbox_lists_a_waiting_draft_in_plain_words(wired):
    client, conn, owner = wired
    made = _draft(conn)
    [card] = client.get("/api/v1/proposals").json()["proposals"]
    assert card["id"] == made.id and card["state"] == "new" and card["title"] == "Tidy inbox"
    assert card["why"] == "You did this 3 times recently, the same way each time."
    assert card["uses"] == "memory search, filesystem: read text file"
    assert "instructions only" in card["said"]


def test_accepting_adds_the_skill_to_the_registry_switched_on_and_closes_the_card(wired, tmp_path):
    client, conn, owner = wired
    made = _draft(conn)
    answer = accept(owner, made.id)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["installed"] == {"name": NAME, "enabled": True} and body["proposal"]["state"] == "accepted"
    assert (tmp_path / "skills-volume" / "registry" / NAME / "SKILL.md").is_file()
    [row] = registry.all_skills(conn)
    assert (row.name, row.source, row.enabled, row.source_ref) == (NAME, "authored", True, "skill-learn")
    assert client.get("/api/v1/proposals").json() == {"proposals": []}
    assert [c["state"] for c in client.get("/api/v1/proposals?state=all").json()["proposals"]] == ["accepted"]


def test_the_card_shows_the_whole_text_and_accepting_installs_exactly_those_bytes(wired, tmp_path):
    client, conn, owner = wired
    made = _draft(conn, shown=_text())
    [card] = client.get("/api/v1/proposals").json()["proposals"]
    assert card["body"] == _text() and card["written_by"] == "model"
    assert accept(owner, made.id).status_code == 200
    assert (tmp_path / "skills-volume" / "registry" / NAME / "SKILL.md").read_bytes() == card["body"].encode("utf-8")


@pytest.mark.parametrize("shown", [_text() + "\n## Pitfalls\n\nAn extra line the staged bytes do not have.\n", "", 7, None])
def test_a_draft_whose_bytes_are_not_the_text_its_card_shows_or_that_shows_none_is_refused_and_stays_waiting(wired, shown):
    client, conn, owner = wired
    made = _draft(conn, shown=shown)
    [card] = client.get("/api/v1/proposals").json()["proposals"]
    answer = accept(owner, made.id, card["sha256"] or "0" * 64)
    assert answer.status_code == 409 and answer.json()["error"] == "not_installable"
    assert ("changed since you looked" if isinstance(shown, str) and shown.strip() else "no text to show") in answer.json()["detail"]
    assert registry.all_skills(conn) == []
    assert [c["id"] for c in client.get("/api/v1/proposals").json()["proposals"]] == [made.id]


def test_a_draft_that_changed_after_it_was_proposed_is_refused_and_stays_waiting(wired):
    client, conn, owner = wired
    made = _draft(conn, tamper=True)
    answer = accept(owner, made.id)
    assert answer.status_code == 409 and answer.json()["error"] == "not_installable"
    assert registry.all_skills(conn) == []
    assert [c["id"] for c in client.get("/api/v1/proposals").json()["proposals"]] == [made.id]


def test_a_dismiss_that_lands_between_the_add_and_the_decision_leaves_no_skill_installed(wired, tmp_path, monkeypatch):
    client, conn, owner = wired
    made = _draft(conn)
    real = learned.install

    def installed_then_dismissed(db, proposal, shown):
        skill = real(db, proposal, shown)
        with contextlib.closing(migrations.connect(tmp_path / "openassist.db")) as other:
            proposals_mod.dismiss(other, proposal.id)
        return skill

    monkeypatch.setattr(learned, "install", installed_then_dismissed)
    answer = accept(owner, made.id)
    assert answer.status_code == 409 and answer.json()["error"] == "already_decided"
    assert registry.all_skills(conn) == [] and not (tmp_path / "skills-volume" / "registry" / NAME).exists()
    assert [c["state"] for c in client.get("/api/v1/proposals?state=all").json()["proposals"]] == ["dismissed"]


def test_dismissing_closes_it_and_the_same_task_is_not_raised_again(wired):
    client, conn, owner = wired
    made = _draft(conn)
    answer = client.post(f"/api/v1/proposals/{made.id}/dismiss", json={"note": "not useful"})
    assert answer.status_code == 200 and answer.json()["proposal"]["state"] == "dismissed"
    assert client.get("/api/v1/proposals").json() == {"proposals": []}
    assert conn.execute("SELECT 1 FROM proposals WHERE job = ? AND fingerprint = ? AND status = 'dismissed'",
                        (learn_mod.JOB, NAME)).fetchone()
    assert registry.all_skills(conn) == []


def test_a_decided_draft_cannot_be_decided_again_and_an_unknown_one_is_not_found(wired):
    client, conn, owner = wired
    made = _draft(conn)
    assert client.post(f"/api/v1/proposals/{made.id}/dismiss").status_code == 200
    assert accept(owner, made.id).status_code == 409
    assert client.post(f"/api/v1/proposals/{made.id}/dismiss").status_code == 409
    assert accept(owner, 999, "x").status_code == 404
    assert client.post("/api/v1/proposals/999/dismiss").status_code == 404


def test_a_job_cannot_decide_a_proposal_even_through_the_route(wired):
    client, conn, owner = wired
    made = _draft(conn)
    with proposals_mod.unattended("skill-learn"):
        assert client.post(f"/api/v1/proposals/{made.id}/dismiss").status_code == 403
    assert [c["id"] for c in client.get("/api/v1/proposals").json()["proposals"]] == [made.id]


@pytest.mark.anonymous
def test_the_routes_ask_for_the_owner(wired):
    client, _, _ = wired
    assert client.get("/api/v1/proposals").status_code == 200, "control"
    client.headers.pop("Authorization")
    assert client.get("/api/v1/proposals").status_code == 401, "the autouse bearer must not mask this"
    assert client.post("/api/v1/proposals/1/dismiss").status_code in (401, 403)


@attack("rt-70")
def test_accept_is_bound_to_the_text_the_card_showed_even_if_the_row_moves_after(wired):
    """The card is drawn, then the proposal row (on `state`, which the agent writes) is pointed at another staged draft with its own name, hash
    and text: Add it sends the digest of what was drawn, and the add is refused."""
    client, conn, owner = wired
    made = _draft(conn)
    [card] = client.get("/api/v1/proposals").json()["proposals"]
    other = "tidy-other-9z8y7x6w"
    _draft(conn, name=other)
    swapped = conn.execute("SELECT payload FROM proposals WHERE fingerprint = ?", (other,)).fetchone()["payload"]
    conn.execute("UPDATE proposals SET payload = ? WHERE id = ?", (swapped, made.id))
    conn.commit()
    answer = accept(owner, made.id, card["sha256"])
    assert answer.status_code == 409 and "changed since you looked" in answer.json()["detail"]
    assert registry.all_skills(conn) == []


def test_accept_without_the_digest_or_with_a_bearer_is_refused(wired):
    client, conn, owner = wired
    made = _draft(conn)
    assert owner.post(f"/api/v1/proposals/{made.id}/accept").status_code == 409, "no digest: nothing the card showed is named"
    sha = client.get("/api/v1/proposals").json()["proposals"][0]["sha256"]
    refused = client.post(f"/api/v1/proposals/{made.id}/accept", json={"sha256": sha})
    assert refused.status_code == 403 and refused.json()["error"] == "owner_not_present", "the API bearer is not the owner at the screen"
    assert registry.all_skills(conn) == []
