"""One API layer, two faces — asserted rather than asserted-about."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db

TOKEN = "compat-token"

# The columns that must match between the two faces.
COMPARED = ("kind", "provider", "model", "tier", "ns", "allowed", "status")


#: What the network guard says, matched by the test that proves it trips.
OFF_THE_BOX = "a parity turn reached the network"

#: The credentials process's model route. A request for it means a turn built a real client.
CHAT_ROUTE = "/v1/chat"


@pytest.fixture
def wired(tmp_path, monkeypatch, threads_end_with_the_test):
    """Both faces, in front of the same database, answering from the same scripted model."""
    import urllib.error
    import urllib.request

    from tests.doubles import ReplayClient, use_scripted_model

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    # hostd_client._require_bearer() refuses locally with no bearer at all; this fixture's
    # job is the NETWORK guard below, so a standing one stands in here.
    monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_TOKEN", TOKEN)

    def scripted(*_args, **_kwargs):
        return ReplayClient([{"text": "four", "tokens_in": 42, "tokens_out": 7}] * 8)

    use_scripted_model(monkeypatch, scripted)

    reached: list[str] = []

    def never_off_the_box(request, *_args, **_kwargs):
        reached.append(getattr(request, "full_url", str(request)))
        raise urllib.error.URLError(f"{OFF_THE_BOX}: {reached[-1]}")

    monkeypatch.setattr(urllib.request, "urlopen", never_off_the_box)

    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    client.reached = reached
    yield client, conn
    conn.close()


def _rows(conn, trace_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM events WHERE trace_id = ? ORDER BY id", (trace_id,))]


# One name in both arms: the point is that the two FACES agree, so the routing input is held
# constant. `openassist-auto` runs on `models.chain`, which the fixture sets.
MODEL = "openassist-auto"


def _native_turn(client, text="what is two plus two"):
    session = client.post("/api/v1/sessions", json={"title": "native"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": text, "model": MODEL}) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    return session, body


def _compat_turn(client, text="what is two plus two"):
    response = client.post("/v1/chat/completions", json={
        "model": MODEL, "stream": False,
        "messages": [{"role": "user", "content": text}]})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_turn_through_either_face_never_reaches_the_network(wired):
    """Both turns answer from the scripted client and no socket was asked for."""
    client, conn = wired
    _compat_turn(client)
    _native_turn(client)
    rows = conn.execute("SELECT adapter, status FROM runs").fetchall()
    assert [(r["adapter"], r["status"]) for r in rows] == [("provider:ollama-local", "ok")] * 2
    chats = [url for url in client.reached if url.endswith(CHAT_ROUTE)]
    assert not chats, f"a parity turn asked for a real model call: {chats}"


def test_the_network_guard_trips_on_the_seam_the_product_uses(wired):
    """A GUARD NOTHING CAN TRIP IS A GUARD NOBODY CAN TRUST."""
    from core.clients import hostd as hostd_client

    client, _conn = wired
    with pytest.raises(Exception):
        hostd_client.fetch_json(CHAT_ROUTE, method="POST", body={})
    assert client.reached and client.reached[-1].endswith(CHAT_ROUTE)


def test_both_faces_exist_and_answer(wired):
    client, _conn = wired
    models = client.get("/v1/models")
    assert models.status_code == 200
    assert any(m["id"].startswith("openassist-") for m in models.json()["data"])


def test_a_compat_turn_lands_runs_and_events_like_a_native_one(wired):
    """The load-bearing assertion."""
    client, conn = wired

    _compat_turn(client)
    compat_runs = conn.execute(
        "SELECT trace_id, ns, tier, adapter, status, source FROM runs "
        "ORDER BY started_ts DESC LIMIT 1").fetchone()
    assert compat_runs is not None, "the compat face wrote no run row at all"

    _native_turn(client)
    native_runs = conn.execute(
        "SELECT trace_id, ns, tier, adapter, status, source FROM runs "
        "ORDER BY started_ts DESC LIMIT 1").fetchone()
    assert native_runs["trace_id"] != compat_runs["trace_id"]

    # Same routing decision for the same words.
    for column in ("ns", "tier", "adapter"):
        assert native_runs[column] == compat_runs[column], (
            f"the two faces routed the same prompt differently on {column!r}: "
            f"native={native_runs[column]!r} compat={compat_runs[column]!r}")

    native = _rows(conn, native_runs["trace_id"])
    compat = _rows(conn, compat_runs["trace_id"])
    assert native and compat, "one face produced no ledger rows"
    assert len(native) == len(compat), f'different numbers of ledger rows: native={len(native)} compat={len(compat)}'

    for a, b in zip(native, compat):
        for column in COMPARED:
            assert a[column] == b[column], f'ledger row differs on {column!r}'


def test_the_two_faces_are_told_apart_by_source_not_by_the_route_they_took(wired):
    """They must be distinguishable."""
    client, conn = wired
    _compat_turn(client)
    _native_turn(client)

    sources = [r["source"] for r in conn.execute(
        "SELECT source FROM runs ORDER BY started_ts")]
    assert len(sources) == 2
    assert len(set(sources)) == 2, f"both faces recorded the same source: {sources}"


def test_a_compat_turn_is_metered_into_the_same_ledger(wired):
    """`/ledger` must count both."""
    client, conn = wired
    before = client.get("/api/v1/ledger").json()
    _compat_turn(client)
    after = client.get("/api/v1/ledger").json()

    assert after["model_calls"] > before["model_calls"], "a compat turn did not increase the ledger's model-call count"


def test_the_compat_face_needs_the_token_too(wired):
    """It can spend. Open WebUI being a friendly client is not an authorisation."""
    client, _conn = wired
    response = client.post("/v1/chat/completions",
                           headers={"Authorization": ""},
                           json={"model": "openassist-auto",
                                 "messages": [{"role": "user", "content": "hi"}]})
    assert response.status_code == 401


# ADR-018 retired the finance/health pairing, and with it the single test that used to
# live here.

#: The brain these two tests move off the shipped posture.
DIALLED_NS = "health"


# `_shipped_open` STOOD HERE — the anti-vacuity guard for two tests that set a posture and needed the brain to
# not already have it.


# `core/chat.py`'s docstring calls this difference "DELIBERATE and stays", and until now nothing held it:
# `core/api/v1/openai_compat.py::_answer_text` could be flattened to plain `outcome.output` with the whole
# chat lane green, which was demonstrated rather than supposed.

#: The two strings this face adds, quoted from `_answer_text` rather than described.
REFUSAL_PREFIX = "⛔ Refused by policy: "
PAUSE_PARAGRAPH = "⏸ **Paused for your approval**"


def _assistant_text(conn, session_id: str) -> str:
    row = conn.execute(
        "SELECT content FROM messages WHERE session_id = ? AND role = 'assistant' "
        "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
    assert row is not None, f"no assistant row was written for session {session_id!r}"
    return row["content"]


def _run_behind(conn, session_id: str):
    """The run row the last assistant turn in this conversation came from."""
    row = conn.execute(
        "SELECT r.trace_id, r.status, r.output FROM runs r JOIN messages m "
        "ON m.trace_id = r.trace_id WHERE m.session_id = ? AND m.role = 'assistant' "
        "ORDER BY m.id DESC LIMIT 1", (session_id,)).fetchone()
    assert row is not None, f"no run row behind the assistant turn in {session_id!r}"
    return row


def _native_text(client, conn, model: str, ask: str) -> str:
    session = client.post("/api/v1/sessions", json={"title": "native"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": ask, "model": model}) as response:
        assert response.status_code == 200
        "".join(response.iter_text())
    return _assistant_text(conn, session["id"])


def _compat_text(client, conn, model: str, ask: str) -> str:
    messages = [{"role": "user", "content": ask}]
    response = client.post("/v1/chat/completions",
                           json={"model": model, "stream": False, "messages": messages})
    assert response.status_code in (200, 403, 409), response.text
    from core.api.v1.openai_compat import session_key

    return _assistant_text(conn, session_key(messages))


def test_a_refusal_is_said_in_words_on_the_compat_face_and_verbatim_on_the_native_one(
        wired, monkeypatch):
    """`⛔ Refused by policy:` is this protocol's refusal banner, because it has no other."""
    import json as _json

    from core.config import routing as dial_mod

    client, conn = wired
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: ())

    compat = _compat_text(client, conn, MODEL, "summarise my last report")
    native = _native_text(client, conn, MODEL, "summarise my last report")

    for row in conn.execute("SELECT status, route FROM runs ORDER BY started_ts DESC LIMIT 2"):
        assert row["status"] == "refused", (
            f"the arm came back {row['status']!r}, so this test is comparing "
            f"the wording of something that was not refused")
        fired = tuple(_json.loads(row["route"] or "{}").get("rules_fired") or ())
        assert "refuse-no-model" in fired, fired

    assert compat == REFUSAL_PREFIX + native, f'the compat face is supposed to add {REFUSAL_PREFIX!r} and nothing else.'
    assert not native.startswith(REFUSAL_PREFIX), (
        "the native face wrote this protocol's refusal banner into its transcript — "
        "mission control renders the refusal from the `done` frame and would show it "
        "twice")


# It drove a `cloud: ask` brain through the compat face and pinned that a paused turn SAYS it paused, because
# this protocol has no approval card to render.


# The refusal test above pins what `_answer_text` ADDS.


def test_an_outcome_with_nothing_to_say_says_so_on_both_faces_and_never_in_one_word(
        wired, monkeypatch):
    """An empty-handed run reads as a sentence with an id in it, through either door."""
    from core.agent.loop import run as run_mod
    from core.api.v1.openai_compat import session_key

    client, conn = wired

    async def empty_handed(*_args, **_kwargs):
        """The shape of an earlier incident: an adapter that ends with no text and no note."""
        return "error", "", 0

    monkeypatch.setattr(run_mod, "execute_provider", empty_handed)

    ask = "what is two plus two"
    messages = [{"role": "user", "content": ask}]
    compat_response = client.post("/v1/chat/completions",
                                  json={"model": MODEL, "stream": False, "messages": messages})
    assert compat_response.status_code == 200, compat_response.text
    compat_session = session_key(messages)

    native_session = client.post("/api/v1/sessions", json={"title": "native"}).json()["id"]
    with client.stream("POST", f"/api/v1/sessions/{native_session}/chat",
                       json={"content": ask, "model": MODEL}) as response:
        assert response.status_code == 200
        "".join(response.iter_text())

    said = {}
    for face, session_id in (("compat", compat_session), ("native", native_session)):
        row = _run_behind(conn, session_id)
        assert row["status"] == "error" and not (row["output"] or ""), (
            f"the {face} arm came back {row['status']!r} with output "
            f"{row['output']!r}, so this test is comparing the wording of an outcome that "
            f"was not empty-handed and the branch under test was never taken")
        said[face] = (_assistant_text(conn, session_id), row)

    for face, (text, row) in said.items():
        assert text == run_mod.transcript_text(
            run_mod.RunOutcome(row["trace_id"], row["status"], "")), (
            f"the {face} face stopped rendering an empty outcome the way "
            f"`transcript_text` does.\n  wrote: {text!r}")
        assert row["trace_id"] in text, f'the {face} face wrote a failure the owner cannot look up'
        assert text.strip() != f"({row['status']})", f'the {face} face wrote the bare parenthesised status'

    compat_text, compat_row = said["compat"]
    native_text, native_row = said["native"]
    assert compat_row["trace_id"] != native_row["trace_id"], "the two arms ran as one run"
    assert (compat_text.replace(compat_row["trace_id"], "ID")
            == native_text.replace(native_row["trace_id"], "ID")), (
        "the two faces disagree about an outcome neither of them is supposed to dress. The "
        "refusal and the pause above are the WHOLE of this protocol's licence to differ; "
        "anything else here is the second pipeline this file exists to catch.\n"
        f"  compat: {compat_text!r}\n  native: {native_text!r}")
