"""`GET /memory/persona`: the owner's PERSONA.md, the identity block a turn would render from it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.agent.context import persona as persona_mod
from tests.doubles import fresh_db
from core.db import migrate as migrations

TOKEN = "persona-route-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    client = TestClient(create_app(db_path))
    client.db_path = db_path
    return client


def get(client):
    r = client.get("/api/v1/memory/persona", headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()


def test_no_persona_yet_is_an_empty_editor_not_an_error(client):
    body = get(client)
    assert body["text"] == "" and body["sha256"] is None
    assert body["bytes_used"] == 0 and body["cut"] is False
    assert body["bytes_budget"] == persona_mod.persona_bytes()
    assert "own assistant" in body["assembled"]


def test_the_route_returns_text_the_assembled_block_and_the_budget(client):
    line = "Call me Ada. Keep answers short."
    saved = client.put("/api/v1/memory/notes/PERSONA.md", headers=AUTH, json={"text": line})
    assert saved.status_code == 200, saved.text
    body = get(client)
    assert body["text"] == line
    assert body["sha256"] == saved.json()["sha256"]
    assert body["bytes_used"] == len(line.encode())
    assert body["bytes_budget"] == persona_mod.persona_bytes()
    assert body["cut"] is False
    lines = body["assembled"].splitlines()
    assert "own assistant" in lines[0], "the identity sentence is not first"
    assert lines[1] == line, "the persona line is not right after the identity sentence"


def test_the_assembled_block_is_what_a_real_first_turn_opens_with(client, monkeypatch):
    """Compared with the system prompt of a real run, minus the one line that depends on the turn's route and tools."""
    import asyncio

    from core.agent.loop import run as run_mod
    from core.agent.loop.run import RunRequest
    from core.memory.app import retrieval as retrieval_mod

    seen: list[str] = []

    async def fake_provider(task, route, ctx, sink, **kwargs):
        seen.append(ctx.system_prompt or "")
        return "ok", "answered", 1

    monkeypatch.setattr(run_mod, "execute_provider", fake_provider)
    client.put("/api/v1/memory/notes/PERSONA.md", headers=AUTH, json={"text": "Be brief."})
    conn = migrations.connect(client.db_path)
    try:
        asyncio.run(run_mod.execute_task(conn, RunRequest(
            text="hello", ns="work", provider=("openai", "gpt-4o"))))
    finally:
        conn.close()
    marker = retrieval_mod.RETRIEVED_HEADING
    turn = [ln for ln in seen[0].splitlines(keepends=True)
            if not ln.startswith("This turn runs on")]
    real = "".join(turn).split(marker)[0]
    assert seen[0] != "".join(turn), "the turn carried no route line to remove"
    assert marker in seen[0]
    assert get(client)["assembled"].split(marker)[0] == real


def test_the_save_writes_persona_md_and_the_next_get_reflects_it(client):
    assert get(client)["text"] == ""
    first = client.put("/api/v1/memory/notes/PERSONA.md", headers=AUTH,
                       json={"text": "One.", "expected_sha256": "NEW_FILE"})
    assert first.status_code == 200, first.text
    again = client.put("/api/v1/memory/notes/PERSONA.md", headers=AUTH,
                       json={"text": "Two.", "expected_sha256": first.json()["sha256"]})
    assert again.status_code == 200, again.text
    body = get(client)
    assert body["text"] == "Two." and "Two." in body["assembled"] and "One." not in body["assembled"]


def test_a_persona_past_the_cap_says_it_is_cut(client, monkeypatch):
    budget = persona_mod.persona_bytes()
    text = "\n".join("y" * 50 for _ in range(budget // 40))
    client.put("/api/v1/memory/notes/PERSONA.md", headers=AUTH, json={"text": text})
    body = get(client)
    assert body["bytes_used"] == len(text.encode()) > budget
    assert body["cut"] is True
    assert f"first {budget} bytes" in body["assembled"]
    assert body["text"] == text, "the editor must hold the whole file, not the cut"


def save(client, **fields):
    body = {"name": "Ada", "you": "Sam", "tone": "Plain and short.", "rules": "Never before 9:00.",
            "expect_sha256": "NEW_FILE", **fields}
    return client.put("/api/v1/memory/persona", headers=AUTH, json=body)


def test_the_fields_read_back_from_a_note_and_two_settings(client):
    body = get(client)
    assert (body["name"], body["you"], body["tone"], body["rules"]) == ("Assistant", "", "", "")
    saved = save(client)
    assert saved.status_code == 200, saved.text
    got = saved.json()
    assert (got["name"], got["you"], got["tone"], got["rules"]) == (
        "Ada", "Sam", "Plain and short.", "Never before 9:00.")
    assert got["text"] == "## Tone\nPlain and short.\n\n## Standing instructions\nNever before 9:00.\n"
    assert got["tokens"] == -(-len(got["text"].encode()) // 4)


def test_a_save_reaches_the_next_conversations_opening_and_the_assistants_name(client):
    got = save(client).json()
    lines = got["assembled"].splitlines()
    assert "You are Ada, Sam's own assistant" in lines[0]
    assert lines[1] == "## Tone"
    assert "Plain and short." in got["assembled"] and "Never before 9:00." in got["assembled"]


def test_a_note_that_moved_since_the_tab_read_it_is_a_409_and_nothing_is_written(client):
    client.put("/api/v1/memory/notes/PERSONA.md", headers=AUTH, json={"text": "Old words."})
    stale = save(client)
    assert stale.status_code == 409 and stale.json()["error"] == "changed"
    assert get(client)["text"] == "Old words." and get(client)["name"] == "Assistant"


def test_saving_the_same_note_again_writes_nothing_but_still_saves_the_name(client):
    first = save(client).json()
    again = save(client, name="Robin", expect_sha256=first["sha256"]).json()
    assert again["sha256"] == first["sha256"] and again["name"] == "Robin"


def test_an_emptied_note_is_saved_as_empty_and_a_blank_name_is_refused(client):
    first = save(client).json()
    cleared = save(client, tone="", rules="", you="", expect_sha256=first["sha256"])
    assert cleared.status_code == 200, cleared.text
    cleared = cleared.json()
    assert (cleared["text"], cleared["you"], cleared["tone"], cleared["rules"]) == ("", "", "", "")
    refused = save(client, name="  ", expect_sha256=cleared["sha256"])
    assert refused.status_code == 400 and refused.json()["error"] == "bad_value"
    assert save(client, name="x" * 61, expect_sha256=cleared["sha256"]).status_code == 400


def test_a_persona_over_the_cap_says_so_and_the_preview_follows_unsaved_fields(client):
    preview = client.post("/api/v1/memory/persona/preview", headers=AUTH, json={
        "name": "Robin", "you": "Alex", "tone": "Dry.", "rules": "x\n" * 2000})
    assert preview.status_code == 200, preview.text
    got = preview.json()
    assert got["cut"] is True and got["bytes_used"] > got["bytes_budget"]
    assert "You are Robin, Alex's own assistant" in got["assembled"]
    assert "cut at a line boundary" in got["assembled"]
    assert get(client)["name"] == "Assistant", "a preview saves nothing"


def test_a_preview_with_no_name_or_form_of_address_reads_as_a_fresh_install(client):
    got = client.post("/api/v1/memory/persona/preview", headers=AUTH, json={}).json()
    assert "You are Assistant, the user's own assistant" in got["assembled"]
    assert got["tokens"] == 0 and got["cut"] is False
