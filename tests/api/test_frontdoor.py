"""The front door: sessions, the native API, auth, and the OpenAI-compatible face."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import v1 as apiv1
from core.api.v1 import openai_compat
from core.sessions import store as S
from core.api import create_app
from tests.doubles import fresh_db
from core.db import migrate as migrate_mod


@pytest.fixture(autouse=True)
def _a_clock_is_watching(monkeypatch):
    """A press is refused where nothing would sweep the row, which is right and is its own test."""
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


@pytest.fixture()
def auth():
    return {"Authorization": "Bearer test-token-abc"}


@pytest.fixture()
def conn(db):
    c = migrate_mod.connect(db)
    yield c
    c.close()


def test_a_conversation_orders_by_seq_not_by_timestamp(conn):
    """Two turns in the same millisecond are ordinary."""
    s = S.create(conn)
    for i in range(6):
        S.append(conn, s.id, "user" if i % 2 == 0 else "assistant", f"turn {i}", status="ok")
    assert [m.content for m in S.messages_of(conn, s.id)] == [f"turn {i}" for i in range(6)]
    assert [m.seq for m in S.messages_of(conn, s.id)] == list(range(6))


def test_the_first_thing_you_said_becomes_the_title(conn):
    s = S.create(conn)
    S.append(conn, s.id, "user", "what did I read about railways last week?")
    assert S.get(conn, s.id).title.startswith("what did I read")


def test_a_long_first_message_is_truncated_not_dropped(conn):
    s = S.create(conn)
    S.append(conn, s.id, "user", "x" * 400)
    title = S.get(conn, s.id).title
    assert len(title) < 100 and title.endswith("…")


def test_an_explicit_title_is_not_overwritten(conn):
    s = S.create(conn, title="Kept")
    S.append(conn, s.id, "user", "something else entirely")
    assert S.get(conn, s.id).title == "Kept"


def test_a_new_conversation_is_titled_from_its_first_line_and_no_model_is_asked(conn):
    """The model titler is gone (step 2b): a conversation's name is `title_from` on its first message, sanitised."""
    s = S.create(conn)
    S.append(conn, s.id, "user", "### Task: what did I read about railways last week?")
    after = S.get(conn, s.id)
    assert after.title == "Task: what did I read about railways last week?"
    assert after.title_source == "derived"

    assert not hasattr(S, "retitle"), "the model titler is back under its old name"

    core_dir = Path(__file__).resolve().parent.parent.parent / "core"
    for path in core_dir.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "def retitle(" not in text, f"{path} still asks a model for a title"
        assert "TITLE_SYSTEM" not in text, f"{path} still carries the model title prompt"
        assert "acceptable_title" not in text, f"{path} still judges a model's title answer"


def test_keeping_a_message_that_is_not_in_that_conversation_is_a_404(client, auth, conn):
    """Addressed by (session, message), not by message alone."""
    a, b = S.create(conn), S.create(conn)
    message = S.append(conn, a.id, "assistant", "something worth keeping")

    reply = client.post(
        f"/api/v1/sessions/{b.id}/messages/{message.id}/remember",
        json={"ns": "work"}, headers=auth)
    assert reply.status_code == 404


def test_ticking_a_todo_that_does_not_exist_is_a_404(client, auth):
    assert client.patch("/api/v1/todos/9999", json={"done": True},
                        headers=auth).status_code == 404


def test_history_excludes_a_turn_that_never_produced_an_answer(conn):
    """A `needs_approval` message is a status line, not something the model said."""
    s = S.create(conn)
    S.append(conn, s.id, "user", "delete the file")
    S.append(conn, s.id, "assistant", "⏸ paused", status="needs_approval")
    S.append(conn, s.id, "user", "actually, never mind")
    history = S.history(conn, s.id)
    assert [h["role"] for h in history] == ["user", "user"]
    assert not any("paused" in h["content"] for h in history)


def test_deleting_a_conversation_keeps_its_runs(conn):
    """A run is a ledger entry."""
    from core.db.events import SqliteEventSink
    from core.types import Caps, new_id, now_ms

    s = S.create(conn)
    trace = new_id()
    SqliteEventSink(conn).start_run(trace, "t", "work", "cheap", "ollama", Caps(), now_ms())
    S.link_run(conn, trace, s.id, "chat")
    S.delete(conn, s.id)

    row = conn.execute("SELECT conversation_id FROM runs WHERE trace_id = ?", (trace,)).fetchone()
    assert row is not None and row["conversation_id"] is None


def test_the_vendor_session_and_our_conversation_are_different_columns(conn):
    """`runs.session_id` is the `claude` CLI's session (used by --resume); `runs.conversation_id` is ours."""
    columns = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    assert {"session_id", "conversation_id"} <= columns


def test_reading_is_open_on_loopback(client):
    for path in ("/api/v1/health", "/api/v1/models", "/api/v1/sessions", "/api/v1/ledger",
                 "/api/v1/approvals", "/api/v1/memory/notes",
                 "/v1/models"):
        assert client.get(path).status_code == 200, path


@pytest.mark.parametrize("method,path,body", [
    ("post", "/api/v1/sessions", {}),
    ("post", "/api/v1/sessions/x/chat", {"content": "hi"}),
    ("post", "/api/v1/approvals/1/decide", {"approve": True}),
    ("delete", "/api/v1/sessions/x", None),
    ("post", "/v1/chat/completions", {"messages": [{"role": "user", "content": "hi"}]}),
    ("post", "/v1/embeddings", {"model": "nomic-embed-text", "input": "hi"}),
])
@pytest.mark.anonymous
def test_anything_that_writes_or_spends_needs_a_token(client, method, path, body):
    call = getattr(client, method)
    response = call(path, json=body) if body is not None else call(path)
    assert response.status_code == 401


def test_a_wrong_token_is_refused(client):
    r = client.post("/api/v1/sessions", json={}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_the_token_is_minted_into_the_vault_and_not_configured(tmp_path, monkeypatch):
    """A secret you have to set up is a secret that gets set to "dev"."""
    from core.security import vault as vault_mod

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    apiv1._base._CACHED = None

    token = apiv1.api_token()
    assert len(token) >= 32
    assert apiv1.api_token() == token, "the token is not stable across calls"

    entry = vault_mod.vault_root() / "core" / "api_token.json"
    assert entry.exists(), "the bearer was minted and nothing durable holds it"
    # SEALED, not merely filed. The whole point of the move is that the data directory can
    # be copied without carrying a usable credential.
    assert token not in entry.read_text(encoding="utf-8")
    assert not apiv1.token_path().exists(), 'the pre-vault file is still there'


def test_the_pre_vault_file_is_migrated_and_then_forgotten(tmp_path, monkeypatch):
    """Copy, verify, forget — in that order, the same order the connector migration uses."""
    from core.security import vault as vault_mod

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    apiv1._base._CACHED = None

    legacy = apiv1.token_path()
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("the-token-a-client-already-holds\n", encoding="utf-8")

    assert apiv1.api_token() == "the-token-a-client-already-holds"
    assert not legacy.exists(), "the pre-vault file survived the migration"
    assert (vault_mod.vault_root() / "core" / "api_token.json").exists()


def test_rotating_the_entry_takes_effect_without_a_restart(tmp_path, monkeypatch):
    """The behaviour the file had, preserved deliberately."""
    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    apiv1._base._CACHED = None

    first = apiv1.api_token()
    apiv1._base.vault_store().put("core", "api_token", {"token": "rotated-by-hand"})

    assert apiv1.api_token() == "rotated-by-hand" != first


def test_a_rotation_inside_one_timestamp_tick_is_still_read(tmp_path, monkeypatch):
    """A coarse or frozen clock gives the rewritten entry the old entry's mtime."""
    import os

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    apiv1._base._CACHED = None

    first = apiv1.api_token()
    entry = apiv1._base.vault_mod().vault_root() / "core" / "api_token.json"
    tick = entry.stat().st_mtime_ns
    apiv1._base.vault_store().put("core", "api_token", {"token": "x" * len(first)})
    os.utime(entry, ns=(tick, tick))
    assert entry.stat().st_mtime_ns == tick

    assert apiv1.api_token() == "x" * len(first) != first


@pytest.mark.anonymous
def test_the_ui_page_carries_no_secret_at_all(client):
    """It used to carry exactly one — the API bearer."""
    from core.views.surfaces import ui as ui

    locked = client.get("/app").text
    assert "test-token-abc" not in locked

    body = client.get("/app", headers={"Authorization": "Bearer test-token-abc"}).text
    assert ui.served_the_shell(body), "the bearer no longer opens the shell at all"
    assert "test-token-abc" not in body, "the shell still hands out the bearer"
    for page in (locked, body):
        assert "ANTHROPIC" not in page


def test_a_vendor_name_reaches_the_picker_only_through_a_row_somebody_added(client):
    """RETIRED AND REPLACED, and the half that went is the half ADR-034 reversed."""
    ids = {m["id"] for m in client.get("/v1/models").json()["data"]}
    assert "openassist-auto" in ids and not [i for i in ids if i.startswith("openassist-health")]

    vendorish = [i for i in ids
                 if any(x in i.lower() for x in ("gpt-", "claude-", "llama", "qwen"))]
    for name in vendorish:
        assert "/" in name, f"{name!r} is a bare picker entry carrying a vendor's model name."
        slug = name.split("/", 1)[0]
        assert not slug.startswith("openassist-"), name


def test_every_row_this_product_ships_is_a_lane_and_not_a_model(client, auth):
    """A row this product ships must never carry a model's name."""
    rows = client.get("/api/v1/models", headers=auth).json()["data"]
    assert {row["id"] for row in rows if row.get("kind") == "class"} == {"openassist-auto"}, (
        "a shipped picker row other than Auto is back. If it names a model it is a promise "
        "the router has to keep on every turn.")


def test_an_unknown_model_falls_back_to_the_router_rather_than_400ing(client, auth):
    """An OpenAI-shaped client sends whatever its config holds."""
    assert apiv1.resolve_model("gpt-4o") == apiv1.MODELS["openassist-auto"]
    assert apiv1.resolve_model(None) == apiv1.MODELS["openassist-auto"]


def test_a_row_offered_as_this_machine_routes_to_this_machine(monkeypatch):
    """A picker row grouped `local` must route to an on-machine adapter when picked."""
    from core.inference import rows as modelrows
    from core.inference import modelcache
    from core.inference.router import ON_MACHINE_ADAPTERS, Policy, route
    from core.types import Caps, TaskSpec

    monkeypatch.setattr(modelcache, "models_for", lambda slug, *a, **k: (
        ("qwen2.5:7b-instruct",) if slug == "ollama-local" else ()))
    picked = modelrows.provider_rows()["ollama-local/qwen2.5:7b-instruct"]
    assert picked["group"] == "local"

    decision = route(TaskSpec(goal="g", raw="g", target_namespace="work"), caps=Caps(),
                     policy=Policy(provider=(picked["provider"], picked["provider_model"])))
    assert decision.adapter in ON_MACHINE_ADAPTERS
    assert decision.model == "qwen2.5:7b-instruct"


def test_a_stateless_client_still_gets_one_conversation():
    """OpenAI clients resend the whole history every turn."""
    first = [{"role": "user", "content": "hello there"}]
    later = [{"role": "user", "content": "hello there"},
             {"role": "assistant", "content": "hi"},
             {"role": "user", "content": "and now something else"}]
    assert openai_compat.session_key(first) == openai_compat.session_key(later)
    assert openai_compat.session_key([{"role": "user", "content": "different"}]) != \
        openai_compat.session_key(first)


def test_content_parts_are_handled_like_plain_text():
    parts = [{"role": "user", "content": [{"type": "text", "text": "hello there"}]}]
    plain = [{"role": "user", "content": "hello there"}]
    assert openai_compat.session_key(parts) == openai_compat.session_key(plain)


def test_a_request_with_no_user_message_is_a_400(client, auth):
    r = client.post("/v1/chat/completions", headers=auth,
                    json={"model": "openassist-local", "messages": [{"role": "system", "content": "x"}]})
    assert r.status_code == 400


def test_embeddings_forwards_to_hostd_with_the_body_as_given(client, auth, fake_hostd):
    """No session, no run and no turn."""
    import json

    import httpx2

    fake_hostd.on("/v1/openai/ollama-local/embeddings", httpx2.Response(200, json={
        "object": "list", "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
        "model": "nomic-embed-text", "usage": {"prompt_tokens": 2, "total_tokens": 2}}))
    response = client.post("/v1/embeddings", headers=auth,
                           json={"model": "nomic-embed-text", "input": "hi"})
    assert response.status_code == 200
    (sent,) = fake_hostd.sent("/v1/openai/ollama-local/embeddings")
    assert sent.method == "POST"
    assert json.loads(sent.content) == {"model": "nomic-embed-text", "input": ["hi"], "encoding_format": "float"}
    assert response.json()["data"][0]["embedding"] == [0.1, 0.2]


def test_embeddings_keeps_the_one_error_shape_on_a_refusal(client, auth, fake_hostd):
    response = client.post("/v1/embeddings", headers=auth,
                           json={"model": "x", "input": "hi", "provider": "openai"})
    assert response.status_code == 400
    payload = response.json()
    assert "error" in payload and "detail" in payload
    assert "local-only" in payload["detail"]
    assert fake_hostd.requests == [], "a refused call never reaches hostd"


def test_embeddings_answers_503_when_hostd_is_unreachable(client, auth, fake_hostd, monkeypatch):
    import httpx2

    from core.inference import sdk

    def unreachable(request):
        raise httpx2.ConnectError("refused")

    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.MockTransport(unreachable))
    response = client.post("/v1/embeddings", headers=auth,
                           json={"model": "x", "input": "hi"})
    assert response.status_code == 503
    payload = response.json()
    assert "error" in payload and "detail" in payload


def test_the_session_view_carries_its_cost_and_provenance(client, auth, conn):
    s = S.create(conn)
    S.append(conn, s.id, "user", "hello")
    data = client.get(f"/api/v1/sessions/{s.id}").json()
    assert data["cost"]["runs"] == 0
    assert [m["role"] for m in data["messages"]] == ["user"]


def test_a_missing_session_is_a_404_not_a_crash(client):
    assert client.get("/api/v1/sessions/nope").status_code == 404
    assert client.get("/api/v1/runs/nope").status_code == 404


def test_creating_and_renaming_and_deleting_a_session_over_the_api(client, auth):
    created = client.post("/api/v1/sessions", json={"title": "one"}, headers=auth).json()
    renamed = client.patch(f"/api/v1/sessions/{created['id']}",
                           json={"title": "two"}, headers=auth).json()
    assert renamed["title"] == "two"
    assert client.delete(f"/api/v1/sessions/{created['id']}", headers=auth).json()["deleted"]
    assert client.get(f"/api/v1/sessions/{created['id']}").status_code == 404


def test_serving_refuses_a_non_loopback_bind(monkeypatch):
    """This used to be a read-only viewer, when binding it widely was merely unwise."""
    from core import api as api_mod

    monkeypatch.delenv("OPENASSIST_ALLOW_REMOTE_UI", raising=False)
    for host in ("0.0.0.0", "10.123.0.20", "::"):
        with pytest.raises(api_mod.NonLoopbackBind, match="spend on your plan"):
            api_mod.resolve_bind(host)


def test_loopback_and_an_explicit_opt_in_are_allowed(monkeypatch):
    from core import api as api_mod

    monkeypatch.delenv("OPENASSIST_ALLOW_REMOTE_UI", raising=False)
    for host in ("127.0.0.1", "localhost", "::1"):
        assert api_mod.resolve_bind(host) == host
    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_UI", "1")
    assert api_mod.resolve_bind("100.64.0.1") == "100.64.0.1"   # a tailnet address


def test_the_ui_override_does_not_cover_a_wildcard_either_on_a_host(monkeypatch):
    """The same hole, on the surface that decides approvals."""
    from core import api as api_mod
    from core.runtime import in_container

    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    if in_container():
        pytest.skip("this process is in a container, where the wildcard is legitimate")

    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_UI", "1")
    for host in ("0.0.0.0", "::", "[::]", "*"):
        with pytest.raises(api_mod.NonLoopbackBind, match="wildcard"):
            api_mod.resolve_bind(host)
    assert api_mod.resolve_bind("100.64.0.1") == "100.64.0.1"


def test_a_container_may_bind_a_wildcard_and_the_marker_alone_is_not_consent(monkeypatch):
    """`web` publishes the only port in the four-container split."""
    from core import api as api_mod

    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv("OPENASSIST_ALLOW_REMOTE_UI", "1")
    for host in ("0.0.0.0", "::"):
        assert api_mod.resolve_bind(host) == host

    monkeypatch.delenv("OPENASSIST_ALLOW_REMOTE_UI", raising=False)
    with pytest.raises(api_mod.NonLoopbackBind, match="wildcard"):
        api_mod.resolve_bind("0.0.0.0")


def test_the_bind_address_variable_is_not_dead_on_the_serve_path(monkeypatch):
    """`--host` defaulted to the literal loopback address, so the variable never won."""
    from core import api as api_mod
    from core.cli.parser import build_parser

    assert build_parser().parse_args(["serve"]).host is None

    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    monkeypatch.setenv("OPENASSIST_BIND_ADDR", "127.0.0.1")
    assert api_mod.resolve_bind(build_parser().parse_args(["serve"]).host) == "127.0.0.1"


def test_the_bind_address_env_var_is_honoured(monkeypatch):
    from core import api as api_mod

    monkeypatch.setenv("OPENASSIST_BIND_ADDR", "127.0.0.1")
    assert api_mod.resolve_bind(None) == "127.0.0.1"

def test_run_now_claims_an_occurrence_and_hands_it_to_the_clock(
        client, auth, conn, monkeypatch, no_spawn):
    """The capability existed only as a CLI command."""
    from types import SimpleNamespace

    from core.jobs.scheduler import schedule as schedule_mod

    monkeypatch.setattr(schedule_mod, "load_jobs",
                        lambda: [SimpleNamespace(name="probe")])

    missing = client.post("/api/v1/schedule/jobs/no-such-job/run", headers=auth)
    assert missing.status_code == 404

    response = client.post("/api/v1/schedule/jobs/probe/run", headers=auth)
    assert response.status_code == 200
    body = response.json()
    assert body["started"] is True and body["job"] == "probe"

    assert len(no_spawn) == 0, "run-now started a process — the loop is supposed to run on the clock's pass"

    row = conn.execute("SELECT job, status, tapped FROM job_runs WHERE id = ?",
                       (body["occurrence"],)).fetchone()
    assert row is not None and row["job"] == "probe", 'the claim must be a real occurrence row'
    assert row["status"] == "queued", 'the row is claimed and left for the sweep'
    assert row["tapped"] == 1, "a person pressed this and the row does not say so"


def _seed_run(conn, trace, memory_used):
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status,"
        " resumed_count, constrained, memory_used)"
        " VALUES (?, 'q', 'finance', 'cheap', 'claude_cli', 1, 'ok', 0, 0, ?)",
        (trace, memory_used))
    conn.commit()


def test_the_memory_block_resolves_to_display_rows(client, conn):
    """`memory_used` is the literal JSON the run saw and it STAYS on the row."""
    import json as json_mod

    _seed_run(conn, "t-mem", json_mod.dumps([
        {"path": "work/2000-01-01.md", "line_no": 4,
         "claim": "The newsletter renews on the 3rd", "bytes": 58,
         "score": -7.9, "reason": "hit"},
        {"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 40, "reason": "head"},
    ]))

    run = client.get("/api/v1/runs/t-mem").json()
    rows = run["memory_notes"]
    assert [r["note_id"] for r in rows] == [None, None], 'a claim line is not a notes-table row'
    assert rows[0]["title"] == "The newsletter renews on the 3rd"
    assert rows[0]["reason"] == "hit" and rows[0]["score"] == -7.9
    assert rows[1]["title"] == "MEMORY.md", "an item with no claim text titles itself by path"
    assert run["memory_bytes"] == 98
    # the record itself is untouched beside the derived rows
    assert json_mod.loads(run["memory_used"])[0]["path"] == "work/2000-01-01.md"


def test_a_memory_block_this_page_cannot_parse_still_serves_the_run(client, conn):
    """Older runs wrote memory_used in formats predating the JSON rows."""
    _seed_run(conn, "t-legacy", "work/0001.md, work/0002.md")
    run = client.get("/api/v1/runs/t-legacy").json()
    assert run["memory_notes"] is None
    assert run["memory_used"] == "work/0001.md, work/0002.md"


@pytest.mark.parametrize("said, expected", [
    ("### Task: audit the gateway policy\n\nWalk every rule.", "Task: audit the gateway policy"),
    ("```\nSELECT * FROM events\n```\nwhat does this tell me", "SELECT * FROM events"),
    ("* draft a list\n* keep it short", "draft a list"),
    ("> quoted opener", "quoted opener"),
    ("1. first thing", "first thing"),
    ("\n\n   what did i read this week", "what did i read this week"),
    # The two that must NOT be touched.
    ("#hashtag not a heading", "#hashtag not a heading"),
    ("C# versus F# for this", "C# versus F# for this"),
])
def test_a_derived_title_loses_its_markdown_and_nothing_else(conn, said, expected):
    """The rail read `### Task:` and ```` ``` ```` as conversation names."""
    s = S.create(conn)
    S.append(conn, s.id, "user", said)
    assert S.get(conn, s.id).title == expected


def test_titles_derived_before_the_sanitiser_are_repaired_without_a_model(conn):
    """The half the widened gate cannot reach: conversations already named badly."""
    bad = S.create(conn)
    S.append(conn, bad.id, "user", "### Task: audit the gateway policy")
    # Put the pre-sanitiser title back, which is what these rows really hold.
    with conn:
        conn.execute("UPDATE sessions SET title = ? WHERE id = ?",
                     ("### Task: audit the gateway policy", bad.id))

    mine = S.create(conn)
    S.append(conn, mine.id, "user", "### something I named myself")
    S.rename(conn, mine.id, "### I typed these hashes on purpose")

    moved = S.resanitise_titles(conn)

    assert moved == 1
    assert S.get(conn, bad.id).title == "Task: audit the gateway policy"
    assert S.get(conn, mine.id).title == "### I typed these hashes on purpose", 'a name a person chose was rewritten'

    # Idempotent: a second pass moves nothing, which is what makes it safe at every boot.
    assert S.resanitise_titles(conn) == 0


def test_an_empty_conversation_does_not_spend_one_of_the_rows_you_asked_for(conn):
    """The rail dropped conversations nobody had spoken in — in the BROWSER."""
    spoken = S.create(conn)
    S.append(conn, spoken.id, "user", "a conversation with something in it")
    empty_a, empty_b = S.create(conn), S.create(conn)
    # STAMPED, because three rows made in one millisecond tie on `updated_ms` and the listing then breaks the
    # tie on `id DESC` — a random hex string.
    with conn:
        for offset, sid in ((3, spoken.id), (2, empty_a.id), (1, empty_b.id)):
            conn.execute("UPDATE sessions SET updated_ms = ? WHERE id = ?",
                         (1_700_000_000_000 - offset * 60_000, sid))

    # The premise: the empty ones are NEWER, so an unfiltered limit spends itself on them.
    unfiltered = S.listing(conn, limit=2)
    assert {s.id for s in unfiltered} == {empty_a.id, empty_b.id}

    rows = S.listing(conn, limit=2, spoken_in_only=True)
    assert [s.id for s in rows] == [spoken.id], 'an empty conversation still consumed a row of the limit'

    kept = S.listing(conn, limit=2, spoken_in_only=True, keep=empty_b.id)
    assert empty_b.id in {s.id for s in kept}, (
        "the conversation being stood on vanished out from under the person typing in it")


def test_searching_conversations_reaches_past_the_limit(conn):
    """Asked for against a conversation rail that had no search at all."""
    match = S.create(conn)
    S.append(conn, match.id, "user", "when is the vet appointment for Biscuit")
    noise = [S.create(conn) for _ in range(3)]
    for i, session in enumerate(noise):
        S.append(conn, session.id, "user", f"something unrelated {i}")
    with conn:
        for offset, sid in enumerate([s.id for s in noise] + [match.id]):
            conn.execute("UPDATE sessions SET updated_ms = ? WHERE id = ?",
                         (1_700_000_000_000 - offset * 60_000, sid))

    # The premise: the match is off the end of a two-row page, so a browser filter is blind.
    assert match.id not in {s.id for s in S.listing(conn, limit=2)}

    found = S.listing(conn, limit=2, query="vet")
    assert [s.id for s in found] == [match.id]


def test_search_reads_what_was_said_not_only_what_it_was_named(conn):
    """Titles are DERIVED from the opening turn, so the thing a person remembers about a conversation — a name."""
    session = S.create(conn)
    S.append(conn, session.id, "user", "hello")
    S.append(conn, session.id, "assistant", "the Fairweather ticket number is 546902")
    with conn:
        conn.execute("UPDATE sessions SET title = ? WHERE id = ?", ("hello", session.id))

    assert [s.id for s in S.listing(conn, query="Fairweather")] == [session.id]
    assert [s.id for s in S.listing(conn, query="546902")] == [session.id]


def test_a_percent_sign_in_the_search_box_is_a_percent_sign(conn):
    """`%` and `_` are literal characters to the person typing them and wildcards to SQLite."""
    target = S.create(conn)
    S.append(conn, target.id, "user", "the window is 100% used")
    other = S.create(conn)
    S.append(conn, other.id, "user", "nothing numeric here")

    found = {s.id for s in S.listing(conn, query="100%")}
    assert found == {target.id}, "the wildcard escaped and matched everything"
    # A bare `%` is a search for the character, so it matches the one conversation that
    # contains one — NOT every conversation, which is what an unescaped LIKE would do.
    assert {s.id for s in S.listing(conn, query="%")} == {target.id}, (
        "a bare wildcard matched the whole table instead of a literal percent sign")


def test_an_empty_search_is_not_a_search(conn):
    """A cleared box must restore the list rather than filter it to nothing."""
    session = S.create(conn)
    S.append(conn, session.id, "user", "anything at all")

    assert [s.id for s in S.listing(conn, query="")] == [session.id]
    assert [s.id for s in S.listing(conn, query="   ")] == [session.id]
    assert [s.id for s in S.listing(conn, query=None)] == [session.id]


def test_the_repair_reaches_the_rows_that_predate_the_column(conn):
    """A NULL `title_source` means the row was written before the column existed."""
    old = S.create(conn)
    S.append(conn, old.id, "user", "### Task: generate a concise title")
    with conn:
        conn.execute("UPDATE sessions SET title = ?, title_source = NULL WHERE id = ?",
                     ("### Task: generate a concise title", old.id))

    # The premise, so this cannot pass by the row having quietly acquired a source.
    assert conn.execute("SELECT title_source FROM sessions WHERE id = ?",
                        (old.id,)).fetchone()[0] is None

    assert S.resanitise_titles(conn) == 1, (
        "a conversation named before the column existed was skipped by the repair written "
        "to fix exactly those names")
    assert S.get(conn, old.id).title == "Task: generate a concise title"


def test_the_legacy_file_survives_a_vault_that_will_not_keep_the_token(tmp_path, monkeypatch):
    """COPY, VERIFY, FORGET — and the order is the whole test."""
    from core.security import vault as vault_mod

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    apiv1._base._CACHED = None
    monkeypatch.setattr(vault_mod.LocalEncryptedStore, "put",
                        lambda self, mount, path, data: {"version": 1})

    legacy = apiv1.token_path()
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("the-only-copy\n", encoding="utf-8")

    assert apiv1.api_token() == "the-only-copy"
    assert legacy.exists(), 'the vault kept nothing and the pre-vault file was deleted anyway'


def test_a_long_conversation_names_its_dropped_head_instead_of_vanishing_it(conn):
    """The 20-turn slice used to discard everything before it silently."""
    from core.sessions import store as sess

    sid = sess.create(conn, ns="work").id
    for i in range(25):
        sess.append(conn, sid, "user", f"question number {i} about the plan")
        sess.append(conn, sid, "assistant", f"answer {i}", status="ok")

    out = sess.history(conn, sid)
    assert out[0]["role"] == "user"
    assert "no longer replayed" in out[0]["content"]
    assert "question number 0" in out[0]["content"] or "question number 4" in out[0]["content"], (
        out[0]["content"])
    # the replayed tail is intact and ordered
    assert out[-1]["content"] == "answer 24"

    short = sess.create(conn, ns="work").id
    sess.append(conn, short, "user", "one question")
    sess.append(conn, short, "assistant", "one answer", status="ok")
    brief = sess.history(conn, short)
    assert all("no longer replayed" not in m["content"] for m in brief)


# Two `except Exception: pass` became a raise.


def test_a_vault_that_cannot_be_opened_refuses_instead_of_minting(tmp_path, monkeypatch):
    """The swallow is gone, and the sentence names both ways out."""
    from core.api.v1 import _base

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    # A directory this process cannot create: the vault opens onto nothing and the write
    # fails, which is exactly the shape of a mount that is not there.
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", "/nonexistent-ro/vault")
    _base._CACHED = None

    with pytest.raises(_base.TokenUnavailable) as caught:
        _base.api_token()

    said = str(caught.value)
    assert "/nonexistent-ro/vault" in said, "the message must name the path it actually tried"
    assert "OPENASSIST_API_TOKEN" in said, "the message must name the variable that fixes it"


def test_a_missing_entry_is_not_a_refusal(tmp_path, monkeypatch):
    """The line between "cannot open" and "holds nothing", which decides every first run."""
    from core.api.v1 import _base

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)
    _base._CACHED = None

    assert len(_base.api_token()) >= 32


# where the room can read it ---


def test_in_a_container_an_unset_token_refuses_without_reaching_the_vault(tmp_path, monkeypatch):
    """`web` has no `secrets` mount — only `credentials` does."""
    from core.api.v1 import _base

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    _base._CACHED = None

    with pytest.raises(_base.TokenUnavailable) as caught:
        _base.api_token()

    said = str(caught.value)
    assert "OPENASSIST_API_TOKEN" in said, "the message must name the variable that fixes it"
    assert "mint-secrets.sh" in said, "and the one thing allowed to mint it"
    assert not (tmp_path / "vault").exists(), 'reaching the vault at all is the bug'


def test_the_host_lane_is_unchanged_by_the_container_guard(tmp_path, monkeypatch):
    """The one lane the container guard must not touch: on a host."""
    from core.api.v1 import _base

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("OPENASSIST_VAULT_DIR", raising=False)
    monkeypatch.delenv("OPENASSIST_IN_CONTAINER", raising=False)
    _base._CACHED = None

    assert len(_base.api_token()) >= 32


def test_serve_exits_two_rather_than_binding_a_port_it_cannot_authenticate(
        tmp_path, monkeypatch, capsys):
    """Resolved once, before anything binds."""
    import argparse

    from core.api.v1 import _base
    from core.cli.runs import _cmd_serve

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", "/nonexistent-ro/vault")
    monkeypatch.setenv("OPENASSIST_NO_GATEWAY", "1")
    _base._CACHED = None

    # `_start_children` is stubbed so this test cannot spawn a real child: if `OPENASSIST_SCHEDULER` is truthy
    # in the ambient environment (nothing here sets it either way), a real start spawns a real `core.cli
    # schedule daemon` subprocess that outlives this test and leaves `core.runtime._scheduler_child` pointed
    # at it — `tests/scheduler/test_clock_kick.py::test_a_kick_at_a_dead_child_forgets_it...`'s whole subject
    # is the stale-pid hazard that produces, so it is stubbed here rather than left to the ambient flag's
    # luck.
    monkeypatch.setattr("core.cli.runs._start_children", lambda active: None)

    # If the refusal did not land, this would reach `serve()` and block on a real port.
    def _must_not_be_reached(*_a, **_k):                                     # pragma: no cover
        raise AssertionError("serve() was reached with no resolvable bearer")

    monkeypatch.setattr("core.api.serve", _must_not_be_reached)

    code = _cmd_serve(argparse.Namespace(db=None, port=0, host="127.0.0.1"))

    assert code == 2
    said = capsys.readouterr().err
    assert "/nonexistent-ro/vault" in said and "OPENASSIST_API_TOKEN" in said


def test_a_serve_refused_for_a_missing_token_spawns_no_child(tmp_path, monkeypatch):
    """A refused serve spawns nothing."""
    import argparse

    from core.api.v1 import TokenUnavailable
    from core.cli.runs import _cmd_serve

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_NO_GATEWAY", "1")

    def _no_token():
        raise TokenUnavailable("this instance has no API bearer")

    monkeypatch.setattr("core.cli.runs.api_token", _no_token)

    spawned: list[object] = []
    monkeypatch.setattr("core.cli.runs._start_children",
                        lambda active: spawned.append(active))

    def _must_not_be_reached(*_a, **_k):                                     # pragma: no cover
        raise AssertionError("serve() was reached with no resolvable bearer")

    monkeypatch.setattr("core.api.serve", _must_not_be_reached)

    code = _cmd_serve(argparse.Namespace(db=None, port=0, host="127.0.0.1"))

    assert code == 2
    assert spawned == [], "a serve refused for a missing token started a child"


@pytest.mark.anonymous
def test_the_sign_in_page_still_renders_when_the_vault_will_not_open(tmp_path, monkeypatch):
    """THE ONE SURFACE WHOSE JOB IS TO SAY THIS INSTANCE WILL NOT LET YOU IN must not be the surface that breaks
    when it will not."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.api.v1 import _base

    monkeypatch.delenv("OPENASSIST_API_TOKEN", raising=False)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_NO_GATEWAY", "1")
    _base._CACHED = None

    with TestClient(create_app(), raise_server_exceptions=False) as client:
        monkeypatch.setenv("OPENASSIST_VAULT_DIR", "/nonexistent-ro/vault")
        _base._CACHED = None

        page = client.get("/app", headers={"Accept": "text/html"})
        assert page.status_code == 503, "not 500 — the request is fine, the instance is not"
        assert "/nonexistent-ro/vault" in page.text

        # A machine asking gets JSON with the same sentence, not a page.
        probe = client.get("/api/v1/memory/changes", headers={"Accept": "application/json"})
        assert probe.status_code == 503, probe.text[:300]
        assert probe.json()["error"] == "vault_unavailable"
        assert "/nonexistent-ro/vault" in probe.json()["detail"]


def test_a_chat_opened_with_a_greeting_is_named_by_the_first_message_that_says_something(conn):
    """A chat stayed "hi" after 22 turns."""
    s = S.create(conn)
    S.append(conn, s.id, "user", "hi")
    S.append(conn, s.id, "assistant", "Hello! How can I help?", status="ok")
    assert S.get(conn, s.id).title == "hi"
    S.append(conn, s.id, "user", "thanks")
    assert S.get(conn, s.id).title == "hi"
    S.append(conn, s.id, "user", "How do git refs and the object store fit together?")
    assert S.get(conn, s.id).title == "How do git refs and the object store fit together?"
    S.append(conn, s.id, "user", "and what about packfiles?")
    assert S.get(conn, s.id).title == "How do git refs and the object store fit together?"
    assert S.resanitise_titles(conn) == 0
    assert S.get(conn, s.id).title == "How do git refs and the object store fit together?"

    subject = S.create(conn)
    S.append(conn, subject.id, "user", "Kubernetes")
    S.append(conn, subject.id, "user", "how do I drain a node?")
    assert S.get(conn, subject.id).title == "Kubernetes"

    mine = S.create(conn)
    S.append(conn, mine.id, "user", "hey")
    S.rename(conn, mine.id, "hey")
    S.append(conn, mine.id, "user", "plan the trip to Rome")
    assert S.get(conn, mine.id).title == "hey", "a name the owner typed is theirs, even a thin one"
