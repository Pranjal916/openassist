""""Allow for this chat" and "Don't ask again for `mkdir`" were on no card on a live install."""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest

from core.agent.loop import replay
from core.security import capability as capability_mod
from core.security import decision_mac, gateway_client, modeverdict
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from core.types import now_ms
from core.util import fingerprint
from tests.agent.test_irreversible_hold_fails_closed import (  # noqa: F401  (the fixtures)
    STANDING, real_gateway, real_gateway_binary)
from tests.api.test_account import _no_state_outlives_a_test, door  # noqa: F401

pytestmark = pytest.mark.slow

#: The real name lookup, before any fixture answers for it.
_LOOKUP = socket.getaddrinfo

#: A throwaway test key, built so a secret scanner does not read the literal as one.
KEY = "-".join(("offer", "02", "approval", "key", "not", "a", "real", "secret"))
MKDIR = "mkdir -p itsdangerous-HEAD/notes"
FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "wire" / "chat-offer-card.json"
#: Fields that differ between any two runs and say nothing of what is drawn.
_VOLATILE = {"id", "trace_id", "span_id", "requested_at", "expires_at", "content_sha256", "input_sha256", "created_ms", "preview_mac", "run_id",
             "session_id", "conversation_id", "mac", "tag"}


@pytest.fixture()
def keyed(monkeypatch, _no_state_outlives_a_test):  # noqa: F811
    """The approval key, set before the gateway starts, so the sentinel signs its verdict and the console checks the tag."""
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    rooms = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: (_LOOKUP(host, *a, **k) if host == "127.0.0.1" else rooms(host, *a, **k)))


def _steady(value):
    if isinstance(value, dict):
        return {k: ("<volatile>" if k in _VOLATILE else _steady(v)) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_steady(v) for v in value]
    return value


def _held_in_a_manual_chat(conn) -> int:
    """A Manual chat whose shell read a listing, and its next line, `mkdir` in the workspace, held by the real sentinel; filed as the loop files it."""
    trace, session = "t-offer-02", "chat-offer-02"
    cap = turn_mod.begin_turn(trace, owner_text="clone itsdangerous and make a notes folder in it", session_id=session, mode="manual")
    call = {"ns": "work", "tool": "bash", "cwd": "/workspace", "runner_boot": "boot-offer-02"}
    with capability_mod.use(cap):
        read = gateway_client.authorize(trace_id=trace, span_id="call-ls", tool_input={"command": "ls"}, **call)
        held = gateway_client.authorize(trace_id=trace, span_id="call-mkdir", tool_input={"command": MKDIR}, **call)
    assert read.allowed, "control: the listing was not let through, so the chat never read anything"
    assert held.needs_approval and held.rule == "manual-asks", f"control: the mkdir was not the Manual chat's own card: {held}"
    chat = sessions_mod.create(conn, title="clone itsdangerous", source="chat").id
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) VALUES (?,?,?,?,?,?,?,?)",
                 (trace, "clone itsdangerous", "work", "hard", "claude_code", now_ms(), "needs_approval", chat))
    arguments = {"command": MKDIR}
    card = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (trace, "call-mkdir", "work", "bash", held.rule, held.reason, now_ms(), MKDIR,
         fingerprint.input_sha256("bash", arguments, "work", "/workspace"), "/workspace")).lastrowid
    replay.checkpoint(conn, trace, "pending_approval",
                      {"span_id": "call-mkdir", "tool": "bash", "arguments": arguments, "ns": "work", "cwd": "/workspace"})
    conn.commit()
    return int(card)


def test_the_real_sentinels_verdict_offers_allow_for_this_chat_on_the_card_the_console_serves(keyed, real_gateway, door, db_conn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", real_gateway)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    monkeypatch.setattr(modeverdict, "_ASKED", {})
    card = _held_in_a_manual_chat(db_conn)

    served = {item["id"]: item for item in door.get("/api/v1/approvals").json()}[card]

    assert served.get("chat_offer") == {"class": "workspace-write", "words": "workspace edits", "prefixes": ["mkdir"]}, served
    assert {"chat", "chat-prefix"} <= set(served["scopes"]), served["scopes"]
    assert served["recommendation"] == {"text": "low risk", "source": "guard"}, "the verdict's tag did not verify"
    assert served["sentence"] == "Create folder notes in itsdangerous-HEAD", "the What line is not what the call does"

    steady = _steady(served)
    if os.environ.get("OA_WRITE_FIXTURES") == "1":
        FIXTURE.write_text(json.dumps(steady, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == steady, (
        "frontend/tests/fixtures/wire/chat-offer-card.json is not the card the console serves now: rerun this test with OA_WRITE_FIXTURES=1")
