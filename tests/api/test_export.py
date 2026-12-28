"""`POST /api/v1/export`: one zip of the memory folder, conversations, tasks and the audit chain."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import export as export_mod
from core.clients import hostd as hostd_mod
from core.db import migrate as migrations
from core.security import rails
from core.sessions import store as sessions_mod
from core.sessions import thread as thread_mod
from core.views.surfaces import ui as ui_mod
from tests.api.test_session_list_bounds import SHIPPED
from tests.doubles import fresh_db

TOKEN = "export-test-bearer-7f3a91"
VAULT_VALUE = "sk-VAULT-VALUE-THAT-MUST-NEVER-BE-EXPORTED"
NOTE = "- the printer is serviced every October — you, chat, 2026-09-23\n".encode()
CRLF_NOTE = b"# Notes\r\nline one\r\n\xc3\xa9 caf\xc3\xa9 \xff\xfe raw\r\n"


def _policy(tmp_path, monkeypatch, **agent) -> None:
    doc = json.loads(json.dumps(SHIPPED))
    doc["agent"].update(agent)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    rails.forget()


@pytest.fixture()
def home(tmp_path, monkeypatch, credentials_process):
    data = tmp_path / "data"
    for name in ("memory", "audit", "vault"):
        (data / name).mkdir(parents=True)
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(data))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(data / "memory"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(data / "audit"))
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(data / "vault"))
    monkeypatch.setenv("OPENASSIST_DB", str(data / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    (data / "api_token").write_text(TOKEN)          # a naive "zip the data dir" would take this
    _policy(tmp_path, monkeypatch)
    (data / "memory" / "memory").mkdir()
    (data / "memory" / "MEMORY.md").write_bytes(NOTE)
    (data / "memory" / "memory" / "2026-09-23.md").write_bytes(CRLF_NOTE)
    for i in range(16):                             # more files than GET /audit reads (14)
        lines = 1200 if i == 15 else 1            # and more lines than it returns (1000)
        (data / "audit" / f"gateway-202609{i + 1:02d}.jsonl").write_bytes(
            b"".join(b'{"seq":%d,"prev":"p","hash":"h%d"}\n' % (n, n) for n in range(lines)))
    conn = fresh_db(data / "openassist.db")
    sessions_mod.create(conn, session_id="open-one", title="Printer")
    thread_mod.append(conn, "open-one", "user", "when is the printer serviced?")
    sessions_mod.create(conn, session_id="old-one", title="Archived thing")
    sessions_mod.archive(conn, "old-one")
    conn.close()
    hostd_mod.provider_key_put("custom", VAULT_VALUE)
    yield data
    rails.forget()


@pytest.fixture()
def client(home):
    c = TestClient(create_app(home / "openassist.db"))
    c.headers.update({"Authorization": f"Bearer {TOKEN}"})
    return c


def _archive(answer) -> zipfile.ZipFile:
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(answer.content))


def test_no_vault_entry_token_or_cookie_is_in_the_archive_and_the_folder_and_chain_are(
        client, home):
    cookie = ui_mod.mint_session("export-test-session-key")
    client.cookies.set(ui_mod.SESSION_COOKIE, cookie)
    answer = client.post("/api/v1/export")
    zf = _archive(answer)

    # CONTROL: the archive is not empty, so the greps below can fail.
    assert zf.read("memory/MEMORY.md") == NOTE
    assert zf.read("memory/memory/2026-09-23.md") == CRLF_NOTE
    assert "audit/gateway-20260901.jsonl" in zf.namelist()

    sealed = [p.read_bytes() for p in (home / "vault").rglob("*") if p.is_file()]
    assert sealed, "the vault fixture must have written something for this wall to guard"
    everything = b"".join(zf.read(n) + n.encode() for n in zf.namelist()) + answer.content
    for secret in (VAULT_VALUE, TOKEN, cookie, cookie.split(".")[0]):
        assert secret.encode() not in everything, secret
    assert not [n for n in zf.namelist() if "vault" in n or "api_token" in n]
    assert all(blob not in everything for blob in sealed if len(blob) > 16)


def test_over_the_bound_refuses_with_the_figure_and_builds_nothing(
        client, home, tmp_path, monkeypatch):
    assert client.post("/api/v1/export").status_code == 200, "control: under the shipped bound"
    _policy(tmp_path, monkeypatch, export_bytes_max=1000)
    refused = client.post("/api/v1/export")
    assert refused.status_code == 413
    body = refused.json()
    assert body["error"] == "export_too_large"
    assert "agent.export_bytes_max" in body["detail"] and "1000 bytes" in body["detail"]
    total = int(body["detail"].split("(")[1].split(" bytes")[0])
    assert total > 1000
    assert refused.headers["content-type"].startswith("application/json")


def test_a_policy_file_without_the_bound_stops_the_start_naming_its_key(
        home, tmp_path, monkeypatch):
    doc = json.loads(json.dumps(SHIPPED))
    del doc["agent"]["export_bytes_max"]
    (tmp_path / "policy.json").write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(tmp_path / "policy.json"))
    rails.forget()
    with pytest.raises(rails.PolicyKeyError, match="agent.export_bytes_max"):
        export_mod._bound()


@pytest.mark.anonymous
def test_it_wants_the_owners_bearer(client):
    assert client.post("/api/v1/export").status_code == 200, "control"
    assert client.post("/api/v1/export", headers={"Authorization": ""}).status_code == 401


def test_the_memory_folder_is_byte_for_byte_and_leaves_out_temporaries_and_escapes(
        client, home, tmp_path):
    memory = home / "memory"
    (memory / "PERSONA.md").write_bytes(b"warm, brief\n")
    (memory / "memory" / ".2026-09-23.md.tmp").write_bytes(b"half a write")
    outside = tmp_path / "outside.md"
    outside.write_bytes(b"not in the folder")
    (memory / "escape.md").symlink_to(outside)
    zf = _archive(client.post("/api/v1/export"))
    held = sorted(n for n in zf.namelist() if n.startswith("memory/"))
    assert held == ["memory/MEMORY.md", "memory/PERSONA.md", "memory/memory/2026-09-23.md"]
    for name in held:
        assert zf.read(name) == (memory / name.removeprefix("memory/")).read_bytes()


def test_the_whole_audit_chain_is_read_from_disk_not_through_the_capped_route(client, home):
    capped = client.get("/api/v1/audit?limit=1000").json()
    assert len(capped["files"]) == 14 and len(capped["lines"]) == 1000, "control: the cap is real"
    zf = _archive(client.post("/api/v1/export"))
    chain = sorted(n for n in zf.namelist() if n.startswith("audit/"))
    assert len(chain) == 16
    for name in chain:
        assert zf.read(name) == (home / "audit" / name.removeprefix("audit/")).read_bytes()
    assert zf.read("audit/gateway-20260916.jsonl").count(b"\n") == 1200


def test_conversations_archived_ones_too_and_the_schedule_are_in_it(client):
    zf = _archive(client.post("/api/v1/export"))
    printer = json.loads(zf.read("conversations/open-one.json"))
    assert [m["content"] for m in printer["messages"]] == ["when is the printer serviced?"]
    assert json.loads(zf.read("conversations/old-one.json"))["archived"]
    schedule = json.loads(zf.read("schedule.json"))
    assert "jobs" in schedule and "history" in schedule


def test_a_conversation_over_the_default_page_is_exported_whole(home):
    conn = migrations.connect(home / "openassist.db")
    sessions_mod.create(conn, session_id="long-one", title="Long")
    for n in range(600):
        thread_mod.append(conn, "long-one", "user", f"msg {n}")
    conn.close()
    c = TestClient(create_app(home / "openassist.db"))
    c.headers.update({"Authorization": f"Bearer {TOKEN}"})
    messages = json.loads(_archive(c.post("/api/v1/export")).read(
        "conversations/long-one.json"))["messages"]
    assert [m["content"] for m in messages] == [f"msg {n}" for n in range(600)]


def test_the_manifest_lists_every_file_with_its_hash_and_names_what_is_left_out(client):
    import hashlib
    zf = _archive(client.post("/api/v1/export"))
    manifest = json.loads(zf.read("manifest.json"))
    listed = {f["path"]: f for f in manifest["files"]}
    assert set(listed) == set(zf.namelist()) - {"manifest.json"}
    for name, entry in listed.items():
        assert entry["bytes"] == len(zf.read(name))
        assert entry["sha256"] == hashlib.sha256(zf.read(name)).hexdigest()
    assert manifest["sections"]["audit"]["files"] == 16
    assert manifest["sections"]["memory"]["files"] == 2
    assert manifest["sections"]["conversations"]["files"] == 2
    assert manifest["limit_bytes"] == SHIPPED["agent"]["export_bytes_max"]
    assert [x["what"] for x in manifest["left_out"]] == [
        "vault entries", "API tokens", "session cookies"]


def test_an_install_with_nothing_yet_still_exports_a_manifest(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "no-memory"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "no-audit"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    conn = fresh_db(tmp_path / "openassist.db")
    conn.close()
    c = TestClient(create_app(tmp_path / "openassist.db"))
    zf = _archive(c.post("/api/v1/export", headers={"Authorization": f"Bearer {TOKEN}"}))
    assert sorted(zf.namelist()) == ["manifest.json", "schedule.json"]
