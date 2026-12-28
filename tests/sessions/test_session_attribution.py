"""The native door says who is knocking."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.sessions import store as sessions_mod


ROOT = Path(__file__).resolve().parents[2]
TOKEN = "session-attribution-token"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    client = TestClient(create_app(path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    return client


def test_a_caller_cannot_declare_itself_the_owner():
    """The whole safety argument for trusting a client-supplied flag, as one assertion."""
    assert sessions_mod.declared("owner") is None
    assert sessions_mod.declared(None) is None
    assert sessions_mod.declared("test_poke") == "test_poke"
    assert sessions_mod.declared("unverified") == "unverified"
    assert sessions_mod.declared("smoke") == "smoke"


def test_a_value_no_reader_understands_is_refused_rather_than_read_as_the_owners():
    """Fail closed in the direction that costs us, not the one that flatters us."""
    with pytest.raises(ValueError):
        sessions_mod.declared("ownr")
    with pytest.raises(ValueError):
        sessions_mod.declared("")


def test_the_two_vocabularies_differ_by_exactly_the_owner():
    """The pin that keeps the rule true after the next person adds a bucket."""
    assert set(sessions_mod.ATTRIBUTIONS) - set(sessions_mod.DECLARABLE) == {"owner"}
    assert set(sessions_mod.DECLARABLE) <= set(sessions_mod.ATTRIBUTIONS)


def test_unverified_is_a_bucket_the_store_will_hold(tmp_path):
    """The fourth bucket exists in the column, not only in a docstring."""
    conn = fresh_db(tmp_path / "openassist.db")
    made = sessions_mod.create(conn, attribution="unverified")
    assert sessions_mod.get(conn, made.id).attribution == "unverified"
    # It is NOT overhead. `overhead` means "the control plane's own work", and `unverified`
    # is precisely the case that column cannot express — nobody knows whose work it was.
    assert conn.execute("SELECT overhead FROM sessions WHERE id = ?",
                        (made.id,)).fetchone()[0] == 0
    conn.close()


def _by_attribution(client) -> dict[str, int]:
    """Conversations per bucket, asked of the list the Chat screen reads."""
    return {bucket: len(client.get(f"/api/v1/sessions?attribution={bucket}").json())
            for bucket in ("owner", "smoke", "test_poke", "unverified")}


def test_the_native_door_records_a_declared_machine(client):
    """The pin on the CALL SITE, which is where the bug lived."""
    made = client.post("/api/v1/sessions", json={"attribution": "test_poke"})
    assert made.status_code == 201, made.text
    assert made.json()["attribution"] == "test_poke"

    listed = client.get("/api/v1/sessions?attribution=test_poke").json()
    assert [s["id"] for s in listed] == [made.json()["id"]]


def test_the_native_door_records_a_declared_unverified(client):
    """The residual the owner's own ruling cannot close, made countable."""
    made = client.post("/api/v1/sessions", json={"attribution": "unverified"})
    assert made.status_code == 201, made.text
    assert made.json()["attribution"] == "unverified"

    counts = _by_attribution(client)
    assert counts["unverified"] == 1
    # Printed, never folded: it must not have arrived in the owner's bucket on the way past.
    assert counts["owner"] == 0


def test_a_body_claiming_owner_changes_nothing_and_is_not_an_error(client):
    """Mission control sends `owner` on every ordinary load."""
    made = client.post("/api/v1/sessions", json={"attribution": "owner"})
    assert made.status_code == 201, made.text
    assert made.json()["attribution"] == "unverified"
    assert _by_attribution(client) == {
        "owner": 0, "smoke": 0, "test_poke": 0, "unverified": 1}


def test_an_unreadable_declaration_is_a_400_not_a_quiet_owner(client):
    bad = client.post("/api/v1/sessions", json={"attribution": "definitely-not-a-bucket"})
    assert bad.status_code == 400, bad.text
    assert _by_attribution(client)["owner"] == 0


def test_an_undeclared_caller_lands_in_the_bucket_that_says_the_door_learned_nothing(client):
    """THE ANTI-DEFLATION PIN, REVERSED ON PURPOSE — read the whole of this."""
    made = client.post("/api/v1/sessions", json={})
    assert made.status_code == 201, made.text
    assert made.json()["attribution"] == "unverified"


@pytest.fixture()
def db(tmp_path):
    conn = fresh_db(tmp_path / "claims.db")
    return conn


def test_owner_is_not_a_birth_state_whatever_the_insert_says(db):
    """The rule moved out of prose and into the schema, and this is the reason it had to."""
    with pytest.raises(Exception, match="birth state"):
        db.execute("INSERT INTO sessions (id, created_ms, updated_ms, attribution) "
                   "VALUES ('a', 1, 1, 'owner')")
    with pytest.raises(Exception, match="birth state"):
        db.execute("INSERT INTO sessions (id, created_ms, updated_ms) VALUES ('b', 1, 1)")

    # And the bucket that says the door learned nothing is ordinary.
    made = sessions_mod.create(db, title="an ordinary one")
    assert made.attribution == "unverified"


def test_a_claim_is_the_only_road_into_owner_and_it_carries_a_receipt(db):
    """What `claim` writes, and what the second trigger refuses without it."""
    made = sessions_mod.create(db, title="his, actually")
    assert made.attribution == "unverified"
    assert made.claimed_ms is None and made.claimed_by == ""

    claimed = sessions_mod.claim(db, made.id, by="token:abcd1234@127.0.0.1")
    assert claimed is not None
    assert claimed.attribution == "owner"
    assert claimed.claimed_by == "token:abcd1234@127.0.0.1"
    assert claimed.claimed_ms and claimed.claimed_ms > 0

    # A hand-rolled relabel that skips the stamps is refused by the database, not by a
    # convention somebody has to remember.
    other = sessions_mod.create(db, title="not claimed")
    with pytest.raises(Exception, match="claim"):
        db.execute("UPDATE sessions SET attribution = 'owner' WHERE id = ?", (other.id,))


def test_a_claim_names_its_claimer_or_it_is_not_a_claim(db):
    """`core/security/approvals.py::decide` learned this first and says so in its own docstring."""
    made = sessions_mod.create(db, title="unclaimed")
    for nothing in ("", "   ", None):
        with pytest.raises(ValueError, match="by"):
            sessions_mod.claim(db, made.id, by=nothing)  # type: ignore[arg-type]
    assert sessions_mod.get(db, made.id).attribution == "unverified"


def test_claiming_twice_does_not_move_the_stamp(db):
    """A re-claim is not a new fact."""
    made = sessions_mod.create(db, title="his")
    first = sessions_mod.claim(db, made.id, by="token:aaaa@local")
    again = sessions_mod.claim(db, made.id, by="token:bbbb@elsewhere")
    assert again.claimed_ms == first.claimed_ms
    assert again.claimed_by == "token:aaaa@local"


def test_claiming_something_that_is_not_there_says_so(db):
    assert sessions_mod.claim(db, "no-such-session", by="token:aaaa@local") is None


def test_the_patch_door_claims_and_refuses_every_other_bucket(client):
    """The wire half."""
    made = client.post("/api/v1/sessions", json={}).json()
    assert made["attribution"] == "unverified"

    for wrong in ("smoke", "test_poke", "unverified"):
        refused = client.patch(f"/api/v1/sessions/{made['id']}", json={"attribution": wrong})
        assert refused.status_code == 400, (wrong, refused.text)

    ok = client.patch(f"/api/v1/sessions/{made['id']}", json={"attribution": "owner"})
    assert ok.status_code == 200, ok.text
    assert ok.json()["attribution"] == "owner"
    # `_decider`'s shape, which is a credential and an origin rather than a name — the
    # honest limit of what a single-tenant system behind one bearer token can prove.
    assert ok.json()["claimed_by"].startswith("token:")
    assert _by_attribution(client) == {
        "owner": 1, "smoke": 0, "test_poke": 0, "unverified": 0}


def test_every_place_the_bundle_starts_a_conversation_declares():
    """Every start of a conversation declares who is knocking (`newSessionBody()`)."""
    root = ROOT / "frontend" / "src"
    offenders: list[str] = []
    callers: list[str] = []
    for path in sorted(root.rglob("*.ts*")):
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if '"/sessions"' not in line or '"POST"' not in line:
                continue
            where = f"{path.relative_to(ROOT)}:{line_no}"
            (callers if "newSessionBody()" in line else offenders).append(where)

    assert not offenders, 'a conversation is started here without declaring who is knocking'
    doors = sorted(where.rsplit(":", 1)[0] for where in callers)
    assert doors == ["frontend/src/surfaces/chat/lazyChat.ts"], 'the door is part of the pin'
