"""Whose conversation is this — pinned at the PRODUCER, because the reader pin missed one."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.sessions import store as sessions_mod

ROOT = Path(__file__).resolve().parents[2]

#: The exact string a smoke test sends.
LEAKED = "Use your Bash tool to run exactly this command, then reply with only its output:"


@pytest.fixture()
def db(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def test_a_conversation_says_whose_work_it_is():
    """`overhead` on a session is `events.overhead`'s word and `events.overhead`'s test — one vocabulary."""
    assert "overhead" in sessions_mod.Session.__dataclass_fields__
    assert sessions_mod.Session.__dataclass_fields__["overhead"].default is False, 'the default has to be FALSE'


def test_the_overhead_default_is_false_and_the_flag_survives_the_round_trip(db):
    """`overhead` ONLY."""
    mine = sessions_mod.create(db, title="the note about the meeting")
    ours = sessions_mod.create(db, title="release smoke test v0.212.0", overhead=True)

    assert sessions_mod.get(db, mine.id).overhead is False
    assert sessions_mod.get(db, ours.id).overhead is True
    assert sessions_mod.get(db, ours.id).to_dict()["overhead"] is True, 'the wire drops it'


def test_the_listing_filters_before_the_limit_not_after(db):
    """The whole reason this is a query argument rather than a browser filter."""
    for i in range(8):
        sessions_mod.create(db, title=f"release smoke test v0.{i}.0", overhead=True)
    mine = sessions_mod.create(db, title="the one I actually had")

    page = sessions_mod.listing(db, limit=4, overhead=False)
    assert [s.id for s in page] == [mine.id], (
        "their conversation was crowded off a four-row page by machine rows the query should "
        "never have spent the limit on")

    assert len(sessions_mod.listing(db, limit=50, overhead=True)) == 8
    assert len(sessions_mod.listing(db, limit=50)) == 9, 'omitting the argument has to list everything'


def test_the_counts_are_a_total_and_not_a_page(db):
    """A control that offers to show you the machine's conversations has to know there are any."""
    for i in range(60):
        sessions_mod.create(db, title=f"release smoke test v0.{i}.0", overhead=True)
    sessions_mod.create(db, title="mine")

    assert sessions_mod.counts(db) == {
        "yours": 1, "machine": 60,
        # The one unmarked row is inside both: `overhead` says it is not the machine's, `attribution` says
        # nobody could tell whose it is.
        "unattributed": 1,
        # `owner` sits at zero here and the zero is the assertion: nothing in this
        # fixture was ever CLAIMED, and claiming is the only road there is.
        "by_attribution": {"owner": 0, "smoke": 0, "test_poke": 60, "unverified": 1},
    }


def test_a_claimed_conversation_leaves_the_doubt_without_leaving_the_rail(db):
    """The pair is the progress bar, and this is the property that makes it one."""
    kept = sessions_mod.create(db, title="mine")
    sessions_mod.create(db, title="also mine")
    assert sessions_mod.counts(db)["unattributed"] == 2
    assert sessions_mod.counts(db)["yours"] == 2

    sessions_mod.claim(db, kept.id, by="the owner, at the rail")

    after = sessions_mod.counts(db)
    assert after["unattributed"] == 1, "claiming did not reduce the doubt"
    assert after["yours"] == 2, 'claiming moved a row out of the default list'
    assert after["by_attribution"]["owner"] == 1


def test_attribution_filters_the_listing_before_the_limit(db):
    """The same argument `test_the_listing_filters_before_the_limit_not_after` makes for `overhead`."""
    for i in range(3):
        sessions_mod.create(db, title=f"release smoke test v0.{i}.0", overhead=True,
                             attribution="smoke")
    for i in range(2):
        sessions_mod.create(db, title=f"dev poke {i}", overhead=True, attribution="test_poke")
    mine = sessions_mod.create(db, title="mine")

    assert len(sessions_mod.listing(db, limit=50, attribution="smoke")) == 3
    assert len(sessions_mod.listing(db, limit=50, attribution="test_poke")) == 2
    assert [s.id for s in
            sessions_mod.listing(db, limit=50, attribution="unverified")] == [mine.id]
    assert sessions_mod.listing(db, limit=50, attribution="owner") == [], 'nothing here was claimed'
    assert len(sessions_mod.listing(db, limit=50)) == 6, 'omitting the argument still lists everything'

    with pytest.raises(ValueError, match="attribution"):
        sessions_mod.listing(db, attribution="nonsense")


def _body(**openassist) -> dict:
    body = {"model": "openassist-auto", "stream": False,
            "messages": [{"role": "user", "content": LEAKED + "\n  echo openassist-smoke-v9"}]}
    if openassist:
        body["openassist"] = openassist
    return body


@pytest.fixture()
def compat(tmp_path, monkeypatch):
    """The compat face in front of a real database, driving a scripted model."""
    from tests.doubles import ReplayClient, use_scripted_model

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "machine-convos-token")
    use_scripted_model(monkeypatch, lambda: ReplayClient([{"text": "openassist-smoke-v9",
                                                           "tokens_in": 9, "tokens_out": 3}] * 4))

    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    client = TestClient(create_app(path))
    client.headers.update({"Authorization": "Bearer machine-convos-token"})
    yield client, conn
    conn.close()


def test_a_caller_that_named_its_own_work_gets_that_name_on_the_conversation(compat):
    """THE PIN THE READER-SIDE FIX DID NOT HAVE, and it drives the endpoint that dropped it."""
    client, conn = compat
    body = _body(label="release smoke test v0.212.0")
    body["model"] = "openassist-auto"
    answer = client.post("/v1/chat/completions", json=body)
    assert answer.status_code == 200, answer.text

    rows = sessions_mod.listing(conn, limit=50)
    assert len(rows) == 1, [r.title for r in rows]
    found = rows[0]
    assert found.title == "release smoke test v0.212.0", found.title
    assert "Bash tool" not in found.title, 'the prompt is the title again'
    assert found.title_source == "human", (
        "a title the caller supplied is a choice and must be protected from a later retitle")
    assert found.overhead is True


def test_a_turn_with_no_label_still_gets_a_title_and_is_not_filed_as_overhead(compat):
    """The other arm of the same call."""
    client, conn = compat
    body = _body()
    body["model"] = "openassist-auto"
    body["messages"] = [{"role": "user", "content": "the note about the meeting"}]
    assert client.post("/v1/chat/completions", json=body).status_code == 200

    found = sessions_mod.listing(conn, limit=50)[0]
    assert found.title.startswith("the note about"), found.title
    assert found.title_source == "derived"
    assert found.overhead is False


def test_a_person_typing_is_never_marked_as_the_machines_work(db):
    """The other arm, and the one that decides whether this filter is safe to ship."""
    from core.api.v1 import openai_compat as mod

    assert mod._is_our_own_work(_body()) is False
    assert mod._is_our_own_work({"messages": []}) is False
    assert mod._is_our_own_work({"openassist": "yes"}) is False, (
        "a caller sending a string where a dict was expected must not crash a chat, and must "
        "not be filed as machine work either")


def test_an_explicit_declaration_beats_the_label_in_both_directions():
    """The label is a signal; the declaration is the contract."""
    from core.api.v1 import openai_compat as mod

    assert mod._is_our_own_work(_body(label="a bench probe")) is True
    assert mod._is_our_own_work(_body(label="a bench probe", overhead=False)) is False
    assert mod._is_our_own_work(_body(overhead=True)) is True


@pytest.fixture()
def client(tmp_path_factory):
    path = tmp_path_factory.mktemp("machine-convos") / "openassist.db"
    conn = fresh_db(path)
    for i in range(3):
        sessions_mod.create(conn, session_id=f"oai-{i}", source="openai",
                            title=f"release smoke test v0.{i}.0", overhead=True)
        sessions_mod.append(conn, f"oai-{i}", "user", LEAKED)
    sessions_mod.create(conn, session_id="mine", title="the note about the meeting")
    sessions_mod.append(conn, "mine", "user", "the note about the meeting")
    conn.close()
    return TestClient(create_app(path))


def test_the_rail_can_ask_for_only_the_owners_conversations(client):
    got = client.get("/api/v1/sessions?spoken_in=true&overhead=false").json()
    assert [s["id"] for s in got] == ["mine"], [s["title"] for s in got]

    machine = client.get("/api/v1/sessions?spoken_in=true&overhead=true").json()
    assert len(machine) == 3, "the machine's conversations must stay REACHABLE, not deleted"

    both = client.get("/api/v1/sessions?spoken_in=true").json()
    assert len(both) == 4, "omitting the filter must return what it always returned"


def test_the_conversation_being_stood_on_stays_listed_even_when_it_is_the_machines(client):
    """A conversation opened by its address (a driven browser's, a job's) is the machine's."""
    got = client.get("/api/v1/sessions?spoken_in=true&overhead=false&keep=oai-1").json()
    assert sorted(s["id"] for s in got) == ["mine", "oai-1"], [s["id"] for s in got]

    other = client.get("/api/v1/sessions?spoken_in=true&overhead=false&keep=mine").json()
    assert [s["id"] for s in other] == ["mine"], "a kept row of the owner's adds nothing and drops nothing"

    nothing = client.get("/api/v1/sessions?spoken_in=true&overhead=false&keep=no-such-session").json()
    assert [s["id"] for s in nothing] == ["mine"], "a keep that names no conversation lists nothing extra"


def test_the_rail_can_ask_for_only_one_attribution_bucket(client):
    """REPAIR, the second pass — `attribution` at the wire, not just the store."""
    poked = client.get("/api/v1/sessions?spoken_in=true&attribution=test_poke").json()
    assert len(poked) == 3

    smoke = client.get("/api/v1/sessions?spoken_in=true&attribution=smoke").json()
    assert smoke == []

    mine = client.get("/api/v1/sessions?spoken_in=true&attribution=unverified").json()
    assert [s["id"] for s in mine] == ["mine"]

    owner = client.get("/api/v1/sessions?spoken_in=true&attribution=owner").json()
    assert owner == [], "the fixture claims nothing, and only a claim reaches `owner`"

    bad = client.get("/api/v1/sessions?attribution=not-a-real-bucket")
    assert bad.status_code == 400, bad.text


def test_the_default_attribution_is_derived_from_overhead(db):
    """`attribution` is optional precisely so every EXISTING caller — every one that only ever learned `overhead`."""
    mine = sessions_mod.create(db, title="the note about the meeting")
    unnamed_machine = sessions_mod.create(db, title="a bench probe", overhead=True)

    assert sessions_mod.get(db, mine.id).attribution == "unverified"
    assert sessions_mod.get(db, mine.id).overhead is False, '`overhead` keeps its own coarser answer'
    assert sessions_mod.get(db, unnamed_machine.id).attribution == "test_poke"


def test_an_explicit_attribution_is_carried_and_validated(db):
    smoke = sessions_mod.create(db, title="release smoke test v0.999.0",
                                overhead=True, attribution="smoke")
    assert sessions_mod.get(db, smoke.id).attribution == "smoke"
    assert sessions_mod.get(db, smoke.id).to_dict()["attribution"] == "smoke", 'the wire drops it'

    with pytest.raises(ValueError):
        sessions_mod.create(db, title="x", overhead=True, attribution="definitely-not-real")


def test_a_curl_poke_gets_the_conservative_bucket_not_the_smoke_label(compat):
    """The other arm, and the one that survives its counterpart."""
    client, conn = compat
    body = _body(label="a driven test hitting the compat door by hand", overhead=True)
    body["model"] = "openassist-auto"
    assert client.post("/v1/chat/completions", json=body).status_code == 200

    found = sessions_mod.listing(conn, limit=50)[0]
    assert found.overhead is True
    assert found.attribution == "test_poke", (
        f"an undeclared machine caller must not be counted as THE release smoke test: "
        f"{found.attribution!r}")


def test_a_person_typing_is_never_filed_as_a_machine_and_never_as_him_either(compat):
    """Both halves, and the second one is the repair."""
    client, conn = compat
    body = _body()
    body["model"] = "openassist-auto"
    body["messages"] = [{"role": "user", "content": "the note about the meeting"}]
    assert client.post("/v1/chat/completions", json=body).status_code == 200

    found = sessions_mod.listing(conn, limit=50)[0]
    assert found.overhead is False
    assert found.attribution == "unverified"


def test_the_attribution_migration_splits_the_existing_overhead_rows(tmp_path):
    """The backfill, driven rather than read."""
    path = tmp_path / "old.db"
    conn = fresh_db(path)
    # THIS TEST RECONSTRUCTS A PRE-068 DATABASE ON PURPOSE, which is the only world where 062's backfill means
    # anything: it fires on rows carrying `attribution = 'owner'`, and since migration 068 no INSERT can
    # produce one.
    conn.execute("DROP TRIGGER sessions_owner_is_not_a_birth_state")
    conn.execute("UPDATE sessions SET overhead = 0, attribution = 'owner'")

    rows = [("smoke", "openai", LEAKED[:60]),
            ("poked", "openai", "a bench probe"),
            ("pasted", "api", LEAKED[:60]),
            ("webui", "openai", "what is in my notes brain"),
            ("own", "api", "the note about the meeting")]
    for sid, source, title in rows:
        conn.execute(
            "INSERT INTO sessions (id, created_ms, updated_ms, title, source, overhead) "
            "VALUES (?, 1, 1, ?, ?, 0)", (sid, title, source))
    # `poked` is machine work the migration cannot fingerprint as the smoke test — the exact shape a curl poke
    # or a driven test leaves behind, and the case 056's own backfill had no way to represent.
    conn.execute("UPDATE sessions SET overhead = 1 WHERE id = 'poked'")
    conn.commit()

    # Only the UPDATEs: `migrations.migrate` above already added both columns, so this
    # replays exactly what an upgrading instance runs against rows it is ALREADY
    # carrying — the ALTER is one-time-only and not what is under test here.
    for name in ("056_session_overhead.sql", "062_session_attribution.sql"):
        sql = (ROOT / "core" / "db" / "schema" / name).read_text()
        for statement in sql.split(";"):
            if "UPDATE sessions" in statement:
                conn.execute(statement)
    conn.commit()

    got = {r["id"]: r["attribution"] for r in
          conn.execute("SELECT id, attribution FROM sessions").fetchall()}
    assert got == {"smoke": "smoke", "poked": "test_poke", "pasted": "owner",
                  "webui": "owner", "own": "owner"}, got

    # AND THEN 068, which is what the same instance runs next and what makes the three `owner` rows above a
    # waypoint rather than a verdict.
    sql = (ROOT / "core" / "db" / "schema"
           / "068_attribution_is_claimed_not_assumed.sql").read_text()
    conn.execute(next(st for st in sql.split(";") if "UPDATE sessions" in st))
    conn.commit()
    ended = {r["id"]: r["attribution"] for r in
             conn.execute("SELECT id, attribution FROM sessions").fetchall()}
    assert ended == {"smoke": "smoke", "poked": "test_poke", "pasted": "unverified",
                     "webui": "unverified", "own": "unverified"}, ended
    conn.close()


def test_the_migration_marks_the_rows_an_install_is_already_carrying(tmp_path):
    """The backfill, driven rather than read."""
    path = tmp_path / "old.db"
    conn = fresh_db(path)
    # THIS TEST RECONSTRUCTS A PRE-068 DATABASE ON PURPOSE, which is the only world where 062's backfill means
    # anything: it fires on rows carrying `attribution = 'owner'`, and since migration 068 no INSERT can
    # produce one.
    conn.execute("DROP TRIGGER sessions_owner_is_not_a_birth_state")
    conn.execute("UPDATE sessions SET overhead = 0")

    rows = [("smoke", "openai", LEAKED[:60]),
            ("pasted", "api", LEAKED[:60]),
            ("webui", "openai", "what is in my notes brain"),
            ("own", "api", "the note about the meeting")]
    for sid, source, title in rows:
        conn.execute(
            "INSERT INTO sessions (id, created_ms, updated_ms, title, source, overhead) "
            "VALUES (?, 1, 1, ?, ?, 0)", (sid, title, source))
    conn.commit()

    # Re-run the migration's own statement against the planted rows, which is what an
    # upgrading instance does to the rows it is already carrying.
    sql = (ROOT / "core" / "db" / "schema" / "056_session_overhead.sql").read_text()
    update = next(s for s in sql.split(";") if "UPDATE sessions" in s)
    conn.execute(update)
    conn.commit()

    marked = {r[0] for r in conn.execute(
        "SELECT id FROM sessions WHERE overhead = 1").fetchall()}
    assert marked == {"smoke"}, (
        f"the backfill marked {sorted(marked)} — it must catch the smoke rows and nothing "
        f"a person could have written")
    conn.close()
