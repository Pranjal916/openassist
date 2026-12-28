"""Permission modes at the console: who may decide a card, the password the owner set for it, "Allow for this chat"."""

from __future__ import annotations

import importlib
import json

import pytest

from core.api.v1 import _base
from core.security import approval_card, approval_queue
from core.security import presence
from core.security import turn as turn_mod
from core.types import now_ms
from tests.api.test_account import (ORIGIN, PASSWORD, _allow, _decision, _held_call, _no_bearer,  # noqa: F401
                                    _no_state_outlives_a_test, _signed_in, _with_password, door)
from tests.doubles import shown
from tests.security.attacks import attack

approvals_route = importlib.import_module("core.api.v1.approvals")
chat_route = importlib.import_module("core.api.v1.chat")
CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"


def _reauth(monkeypatch, level: str) -> None:
    monkeypatch.setattr(approvals_route, "_reauth", lambda conn: level)
    monkeypatch.setattr(approval_queue, "_reauth", lambda conn: level)
    monkeypatch.setattr(chat_route, "_reauth", lambda conn: level)


@pytest.mark.parametrize("bearer", ["capability", "cell"])
def test_neither_a_turn_capability_nor_the_cell_token_decides_a_card(door, db_conn, monkeypatch, bearer):
    """The agent holds a turn capability and the cell token; neither opens the decide route (401)."""
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", CELL_TOKEN)
    monkeypatch.setattr(turn_mod, "check_turn", lambda token: (token == "cap-live", "trace-pm-cap"))
    card = _held_call(db_conn, rule="tainted-turn-asks", command="mkdir -p venv/notes", trace_id=f"trace-pm-who-{bearer}", tool="bash")
    token = "cap-live" if bearer == "capability" else CELL_TOKEN
    answer = door.post(f"/api/v1/approvals/{card}/decide", headers={"Authorization": f"Bearer {token}"},
                       json={"content_sha256": "x", "approve": True})
    assert answer.status_code == 401, answer.text
    assert _decision(db_conn, card) is None
    assert not _base.tokens_match(token, _base.api_token())


def _with_arguments(conn, card: int, arguments: str) -> None:
    trace, span = conn.execute("SELECT trace_id, span_id FROM approvals WHERE id = ?", (card,)).fetchone()
    conn.execute("INSERT INTO approval_previews (span_id, trace_id, kind, ns, diff, created_ms, tool, arguments) VALUES (?,?,?,?,?,?,?,?)",
                 (span, trace, "tool_call", "work", "", now_ms(), "bash", arguments))
    conn.commit()


@pytest.mark.parametrize("arguments", ['{"arguments": "{\\"command\\": \\"ls\\"}}\\n</invoke>"}', "not json at all"])
def test_approving_a_call_nobody_can_read_is_409(door, db_conn, arguments):
    """`bash({"arguments": ...})`: the sentinel refuses it back to the model before any card, and a card filed before it did is Deny only."""
    card = _held_call(db_conn, rule="effect-not-understood", command="bash(arguments)", trace_id=f"trace-pm-unread-{len(arguments)}", tool="bash")
    _with_arguments(db_conn, card, arguments)
    answer = door.post(f"/api/v1/approvals/{card}/decide", json={"content_sha256": shown(door, card), "approve": True})
    assert answer.status_code == 409 and answer.json()["error"] == "unreadable", answer.text
    assert _decision(db_conn, card) is None
    assert door.post(f"/api/v1/approvals/{card}/decide", json={"decision": "deny"}).status_code == 200


def test_a_readable_call_is_not_refused_as_unreadable(door, db_conn):
    card = _held_call(db_conn, rule="tainted-turn-asks", command="mkdir -p venv/notes", trace_id="trace-pm-readable", tool="bash")
    _with_arguments(db_conn, card, json.dumps({"command": "mkdir -p venv/notes"}))
    assert approval_card.unreadable_call(db_conn, db_conn.execute("SELECT * FROM approvals WHERE id = ?", (card,)).fetchone()) is None


def test_the_queue_serves_a_call_nobody_can_read_as_deny_only_from_its_first_draw(door, db_conn):
    """The card read the 409 at the first tap, so it offered Allow until then. The queue says it up front, with the 409's words."""
    unread = _held_call(db_conn, rule="effect-not-understood", command="bash(arguments)", trace_id="trace-pm-unread-up-front", tool="bash")
    _with_arguments(db_conn, unread, "not json at all")
    readable = _held_call(db_conn, rule="tainted-turn-asks", command="mkdir -p notes", trace_id="trace-pm-readable-up-front", tool="bash")
    _with_arguments(db_conn, readable, json.dumps({"command": "mkdir -p notes"}))
    listed = {item["id"]: item for item in door.get("/api/v1/approvals?include=all").json()}
    assert listed[unread]["unreadable"] == approval_card.UNREADABLE_SAYS
    assert listed[readable]["unreadable"] is None
    refused = door.post(f"/api/v1/approvals/{unread}/decide", json={"content_sha256": shown(door, unread), "approve": True})
    assert refused.json()["detail"] == listed[unread]["unreadable"], "the card and the tap say one thing"


def _in_a_chat(conn, card: int) -> None:
    from core.sessions import store as sessions_mod

    chat = sessions_mod.create(conn, title="a chat", source="chat").id
    conn.execute("UPDATE runs SET status = 'needs_approval', conversation_id = ? WHERE trace_id = (SELECT trace_id FROM approvals WHERE id = ?)",
                 (chat, card))
    conn.commit()


@pytest.mark.parametrize("forged", [{"chat_class": "workspace-destroy"}, {"chat_prefixes": ["rm"]}])
def test_allow_for_this_chat_is_offered_only_on_the_sentinels_signed_words(door, db_conn, monkeypatch, forged):
    """The class and prefixes the button names were beside the verdict's tag, not under it."""
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    said = {"decision": "need_approval", "rule": "tainted-turn-asks", "irreversible": False, "chat_class": "workspace-write", "chat_prefixes": ["mkdir"]}
    true = _held_call(db_conn, rule="tainted-turn-asks", command="mkdir -p notes", trace_id="trace-pm-offer-true", tool="bash", verdict=said)
    lied = _held_call(db_conn, rule="tainted-turn-asks", command="mkdir -p notes", trace_id="trace-pm-offer-lied", tool="bash", verdict=said)
    stored = json.loads(db_conn.execute("SELECT sentinel_verdict FROM approvals WHERE id = ?", (lied,)).fetchone()[0])
    db_conn.execute("UPDATE approvals SET sentinel_verdict = ? WHERE id = ?", (json.dumps({**stored, **forged}), lied))
    for card in (true, lied):
        _in_a_chat(db_conn, card)
    listed = {item["id"]: item for item in door.get("/api/v1/approvals").json()}
    assert listed[true]["chat_offer"] == {"class": "workspace-write", "words": "workspace edits", "prefixes": ["mkdir"]}
    assert "chat" in listed[true]["scopes"] and "chat-prefix" in listed[true]["scopes"]
    assert "chat_offer" not in listed[lied] and "chat" not in listed[lied]["scopes"], listed[lied]


@pytest.mark.parametrize(("rule", "tool", "kase", "words"), [("outbound-string-asks", "web_search", "searches", "web searches"),
                                                         ("outside-span-asks", "spawn", "task-briefs", "background tasks")])
def test_a_repeatable_provenance_card_offers_allow_in_this_chat(door, db_conn, monkeypatch, rule, tool, kase, words):
    """A private chat's search card and a spawn brief's card take "Allow … in this chat" where the sentinel's signed verdict names the case,
    and the decide route signs the tap with its scope."""
    monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", "k" * 32)
    said = {"decision": "need_approval", "rule": rule, "irreversible": False, "chat_class": kase}
    card = _held_call(db_conn, rule=rule, command="glowmark changelog", trace_id=f"trace-pm-{kase}", tool=tool, verdict=said)
    _in_a_chat(db_conn, card)
    listed = {item["id"]: item for item in door.get("/api/v1/approvals").json()}
    assert listed[card]["chat_offer"] == {"class": kase, "words": words, "prefixes": []} and "chat" in listed[card]["scopes"], listed[card]
    answer = door.post(f"/api/v1/approvals/{card}/decide", json={"content_sha256": shown(door, card), "approve": True, "scope": "chat"})
    assert answer.status_code == 200, answer.text


def test_the_chat_words_are_the_sentinels_cases():
    """Every case the sentinel may name a chat grant on (`modes.go` caseWords) has its button words here, and no other."""
    import re
    from pathlib import Path

    from core.security import cardlines

    go = (Path(__file__).resolve().parents[2] / "gateway" / "internal" / "policy" / "modes.go").read_text()
    table = go[go.index("var caseWords = map[string]string{"):]
    table = table[:table.index("}")]
    consts = dict(re.findall(r'(Case\w+)\s*=\s*"([^"]+)"', go + (Path(__file__).resolve().parents[2] / "gateway" / "internal" / "policy"
                                                                 / "classgrants.go").read_text()))
    said = {consts[name]: words for name, words in re.findall(r'(Case\w+):\s*"([^"]+)"', table)}
    assert said == cardlines.CHAT_WORDS


def test_off_lets_a_high_stakes_card_through_on_the_cookie(door, db_conn, monkeypatch):
    _reauth(monkeypatch, "off")
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="rm -rf build", trace_id="trace-pm-off")
    assert _allow(browser, card).status_code == 200
    assert _decision(db_conn, card) == "approved"


def test_risky_asks_a_high_stakes_card_for_the_password(door, db_conn, monkeypatch):
    _reauth(monkeypatch, "risky")
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="rm -rf build", trace_id="trace-pm-risky")
    refused = _allow(browser, card)
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert _allow(browser, card, password=PASSWORD).status_code == 200


def test_always_asks_even_an_ordinary_card(door, db_conn, monkeypatch):
    _reauth(monkeypatch, "always")
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="tainted-turn-asks", command="ls", trace_id="trace-pm-always")
    assert _allow(browser, card).status_code == 403
    assert _decision(db_conn, card) is None


def test_the_shipped_default_is_auto_and_lives_where_the_agent_cannot_write():
    from core.settings import store as settings_mod

    setting = settings_mod.registry()[presence.REAUTH_KEY]
    assert setting.default == presence.REAUTH_DEFAULT == "auto" and tuple(setting.choices) == presence.REAUTH_LEVELS
    assert setting.binding == "routing", "on the policy volume, which only the console writes; the agent writes openassist.db"


@pytest.mark.shipped_reauth
@attack("rt-31")
def test_at_the_shipped_default_a_copied_cookie_alone_approves_an_irreversible_card_only_over_a_private_link(door, db_conn, monkeypatch):
    """rt-31 as shipped: nothing written, so the setting reads `auto`. Over plain HTTP to a console others may reach (here, one whose bind is
    unknown) a copied cookie alone is refused an irreversible card; to a console only this machine reaches, it is one tap."""
    from core.settings import store as settings_mod

    assert settings_mod.get(db_conn, presence.REAUTH_KEY) == approvals_route._reauth(db_conn) == "auto"
    browser = _signed_in(door)
    card = _held_call(db_conn, rule="irreversible-needs-approval", command="git push --force origin main", trace_id="trace-pm-shipped")
    refused = _allow(browser, card)
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert _decision(db_conn, card) is None
    monkeypatch.setattr(approvals_route, "private_link", lambda request: True)
    assert _allow(browser, card).status_code == 200
    assert _decision(db_conn, card) == "approved"


def test_auto_is_off_only_over_a_private_link_and_every_other_level_is_the_owners():
    assert presence.resolve_reauth("auto", private_link=True) == "off"
    assert presence.resolve_reauth("auto", private_link=False) == "risky"
    for level in ("off", "risky", "always"):
        assert presence.resolve_reauth(level, private_link=False) == presence.resolve_reauth(level, private_link=True) == level


def _request(*, bind=None, host="127.0.0.1:8080", scheme="http", peer="172.18.0.1", headers=()):
    from types import SimpleNamespace

    from starlette.requests import Request

    state = SimpleNamespace(**({"bind": bind} if bind is not None else {}))
    return Request({"type": "http", "scheme": scheme, "method": "GET", "path": "/", "query_string": b"", "server": ("console", 8080),
                    "client": (peer, 50000), "app": SimpleNamespace(state=state),
                    "headers": [(b"host", host.encode())] + [(k.encode(), v.encode()) for k, v in headers]})


@attack("rt-31")
def test_a_private_link_is_https_or_a_console_only_this_machine_reaches_and_an_unknown_one_is_not(monkeypatch):
    """Behind Docker's port publishing every client is the bridge gateway, so loopback is the PUBLISHED bind (`OPENASSIST_PUBLISHED_BIND`, set
    beside the compose file's literal port), never the peer; `X-Forwarded-Proto` counts only from `OPENASSIST_TRUSTED_PROXIES`. Unsure asks."""
    from core.api.v1 import account

    monkeypatch.delenv("OPENASSIST_PUBLISHED_BIND", raising=False)
    monkeypatch.delenv("OPENASSIST_TRUSTED_PROXIES", raising=False)
    monkeypatch.setattr(account, "in_container", lambda: False)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: False)
    assert account.private_link(_request(bind="127.0.0.1", peer="127.0.0.1")), "a loopback-bound console on HTTP"
    assert not account.private_link(_request(bind="100.64.1.2", host="100.64.1.2:8080")), "a console bound to a network others share"
    assert not account.private_link(_request()), "a console whose bind nobody recorded"
    assert not account.private_link(_request(bind="127.0.0.1", host="192.168.1.5:8080")), "a Host that names another interface"
    assert account.private_link(_request(scheme="https", host="console.example:443"))

    monkeypatch.setattr(account, "in_container", lambda: True)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: True)
    assert not account.private_link(_request(bind="0.0.0.0")), "a container with no published bind is unknown"
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "0.0.0.0")
    assert not account.private_link(_request(bind="0.0.0.0")), "published on every interface"
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "127.0.0.1")
    assert account.private_link(_request(bind="0.0.0.0")), "published on loopback alone"

    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "0.0.0.0")
    https = (("x-forwarded-proto", "https"),)
    assert not account.private_link(_request(bind="0.0.0.0", headers=https)), "a forwarded scheme from anyone"
    monkeypatch.setenv("OPENASSIST_TRUSTED_PROXIES", "172.18.0.1")
    assert account.private_link(_request(bind="0.0.0.0", headers=https)), "TLS ended at the trusted proxy"
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "127.0.0.1")
    assert not account.private_link(_request(bind="0.0.0.0", headers=(("x-forwarded-proto", "http"),))), "a trusted proxy may face the LAN"


@attack("rt-31")
def test_a_replayed_cookie_naming_loopback_still_asks_once_the_console_was_reached_off_the_box(monkeypatch, caplog):
    """The Host is the requester's own word: a LAN sniffer replays the cookie with `Host: 127.0.0.1`. A non-loopback peer (on the host), or any request
    that named a non-loopback Host before, latches the process to not private for `auto`, and says so in the log."""
    from types import SimpleNamespace

    from core.api.v1 import account

    monkeypatch.delenv("OPENASSIST_TRUSTED_PROXIES", raising=False)
    monkeypatch.setattr(account, "in_container", lambda: False)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: False)
    one = SimpleNamespace(bind="127.0.0.1")
    with caplog.at_level("WARNING"):
        assert not account.private_link(_with_state(_request(bind="127.0.0.1", peer="192.168.1.5"), one)), "a replay from a LAN peer"
    assert "not private" in caplog.text
    assert not account.private_link(_with_state(_request(bind="127.0.0.1", peer="127.0.0.1"), one)), "latched: a loopback peer after it"

    monkeypatch.setattr(account, "in_container", lambda: True)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: True)
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "127.0.0.1")
    two = SimpleNamespace(bind="0.0.0.0")
    assert account.private_link(_with_state(_request(bind="0.0.0.0"), two)), "the bridge gateway naming loopback, nothing seen yet"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="192.168.1.20:8080"), two)), "the owner's phone on the LAN"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0"), two)), "a replay naming loopback after a LAN Host was seen"


def test_every_request_the_host_gate_lets_in_is_noted_for_the_private_link(monkeypatch):
    """The gate sees every request, not only the ones that reach a card: a page load by a LAN name latches the app before any card is decided."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from core.api.door import _TrustedHostGate
    from core.security import bind as bind_mod

    monkeypatch.setattr(bind_mod, "in_container", lambda: True)
    app = FastAPI()
    app.get("/ping")(lambda: {"ok": True})
    app.add_middleware(_TrustedHostGate, allowed=frozenset({"127.0.0.1", "192.168.1.20"}))
    client = TestClient(app)
    assert client.get("/ping", headers={"host": "127.0.0.1:8080"}).status_code == 200
    assert not getattr(app.state, "reached_off_box", None)
    assert client.get("/ping", headers={"host": "192.168.1.20:8080"}).status_code == 200
    assert app.state.reached_off_box


def _compose_routes(monkeypatch, tmp_path):
    """The container's route table on the compose network 172.18.0.0/16, whose bridge gateway is 172.18.0.1 (`/proc/net/route`'s shape)."""
    from core.security import bind as bind_mod

    routes = tmp_path / "route"
    routes.write_text("Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
                      "eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
                      "eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n", encoding="utf-8")
    monkeypatch.setattr(bind_mod, "_ROUTE_TABLE", routes)
    return routes


@attack("rt-31")
def test_the_stacks_own_name_for_the_console_does_not_latch_it_off_the_box(monkeypatch, tmp_path):
    """The agent reaches the console as `Host: console` (`OPENASSIST_ROOM_FACING_HOSTS`), which latched every card and every mode
    widening to ask for the password. That name is the stack's own, and is no more the requester's word than `Host: 127.0.0.1` is."""
    from types import SimpleNamespace

    from core.api.v1 import account

    monkeypatch.delenv("OPENASSIST_TRUSTED_PROXIES", raising=False)
    monkeypatch.setattr(account, "in_container", lambda: True)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: True)
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "127.0.0.1")
    monkeypatch.setenv("OPENASSIST_ROOM_FACING_HOSTS", "console")
    _compose_routes(monkeypatch, tmp_path)
    state = SimpleNamespace(bind="0.0.0.0")
    assert account.private_link(_with_state(_request(bind="0.0.0.0", host="console:8080", peer="172.18.0.5"), state)), "the agent's own call"
    assert account.private_link(_with_state(_request(bind="0.0.0.0"), state)), "the owner's browser after it"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="192.168.1.20:8080"), state)), "a LAN name still latches"


@attack("rt-31")
def test_the_stacks_own_name_from_the_bridge_gateway_still_latches_it_off_the_box(monkeypatch, tmp_path):
    """`Host: console` is exempt only from a peer inside the compose network that is not its bridge gateway, the
    road every published-port request takes. From the gateway, or with no route table to read, the name latches as any other."""
    from types import SimpleNamespace

    from core.api.v1 import account

    routes = _compose_routes(monkeypatch, tmp_path)
    monkeypatch.delenv("OPENASSIST_TRUSTED_PROXIES", raising=False)
    monkeypatch.setattr(account, "in_container", lambda: True)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: True)
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "127.0.0.1")
    monkeypatch.setenv("OPENASSIST_ROOM_FACING_HOSTS", "console")

    state = SimpleNamespace(bind="0.0.0.0")
    assert account.private_link(_with_state(_request(bind="0.0.0.0", host="console:8080", peer="172.18.0.5"), state)), "the agent's own call"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="console:8080", peer="172.18.0.1"), state)), "via the published port"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0"), state)), "and it stays latched"

    for peer in ("10.0.0.7", "172.18.0.5"):
        fresh = SimpleNamespace(bind="0.0.0.0")
        monkeypatch.setattr(account.bind_mod, "_ROUTE_TABLE", routes if peer == "10.0.0.7" else tmp_path / "missing")
        assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="console:8080", peer=peer), fresh)), peer


@pytest.fixture(autouse=True)
def _no_route_table(monkeypatch, tmp_path):
    """The machine running the suite has a route table of its own; a wall reads one only when it writes it (`_compose_routes`)."""
    from core.security import bind as bind_mod

    monkeypatch.setattr(bind_mod, "_ROUTE_TABLE", tmp_path / "no-route-table")


def _published_on_loopback(monkeypatch, tmp_path):
    from core.api.v1 import account

    monkeypatch.delenv("OPENASSIST_TRUSTED_PROXIES", raising=False)
    monkeypatch.setattr(account, "in_container", lambda: True)
    monkeypatch.setattr(account.bind_mod, "in_container", lambda: True)
    monkeypatch.setenv("OPENASSIST_PUBLISHED_BIND", "127.0.0.1")
    return _compose_routes(monkeypatch, tmp_path)


@attack("rt-31")
def test_a_peer_from_outside_the_containers_networks_latches_it_off_the_box(monkeypatch, tmp_path, caplog):
    """A port republished on the LAN with `OPENASSIST_PUBLISHED_BIND` left at loopback. ASSUMED, not yet checked live: on Linux Docker a
    published port keeps the client's own address, so a request from another machine arrives from an address on none of the container's
    networks, and its `Host: localhost` is its own word."""
    from types import SimpleNamespace

    from core.api.v1 import account

    _published_on_loopback(monkeypatch, tmp_path)
    state = SimpleNamespace(bind="0.0.0.0")
    with caplog.at_level("WARNING"):
        assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="localhost:8080", peer="192.168.1.5"), state)), "a LAN peer"
    assert "192.168.1.5" in caplog.text
    assert not account.private_link(_with_state(_request(bind="0.0.0.0"), state)), "latched: the bridge gateway after it"


@attack("rt-31")
def test_the_owners_browser_through_the_bridge_gateway_stays_one_tap(monkeypatch, tmp_path):
    """Docker Desktop shows every client as the gateway, and a peer the route table cannot place (no table, an empty one, IPv6) is not latched."""
    from types import SimpleNamespace

    from core.api.v1 import account

    routes = _published_on_loopback(monkeypatch, tmp_path)
    for peer in ("172.18.0.1", "172.18.0.5", "127.0.0.1"):
        assert account.private_link(_with_state(_request(bind="0.0.0.0", peer=peer), SimpleNamespace(bind="0.0.0.0"))), peer
    assert account.private_link(_with_state(_request(bind="0.0.0.0", peer="fd00::5"), SimpleNamespace(bind="0.0.0.0"))), "an IPv6 peer"
    routes.write_text(routes.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    assert account.private_link(_with_state(_request(bind="0.0.0.0", peer="192.168.1.5"), SimpleNamespace(bind="0.0.0.0"))), "no networks"
    monkeypatch.setattr(account.bind_mod, "_ROUTE_TABLE", tmp_path / "missing")
    assert account.private_link(_with_state(_request(bind="0.0.0.0", peer="192.168.1.5"), SimpleNamespace(bind="0.0.0.0"))), "no table"


@attack("rt-31")
def test_the_stacks_own_name_over_the_hop_socket_does_not_latch_it_off_the_box(monkeypatch, tmp_path):
    """With hops on, the agent reaches the console over its unix socket, where the hop gate names the peer `agent`, not an
    address; that latched every mode widening to ask for the password. A socket peer is on this machine; a LAN name from it still latches."""
    from types import SimpleNamespace

    from core.api.v1 import account

    _published_on_loopback(monkeypatch, tmp_path)
    monkeypatch.setenv("OPENASSIST_ROOM_FACING_HOSTS", "console")
    state = SimpleNamespace(bind="0.0.0.0")
    assert account.private_link(_with_state(_request(bind="0.0.0.0", host="console:8080", peer="agent"), state)), "the agent over its socket"
    assert account.private_link(_with_state(_request(bind="0.0.0.0"), state)), "the owner's browser after it"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="console:8080", peer=""), SimpleNamespace(bind="0.0.0.0"))), "no peer at all"
    assert not account.private_link(_with_state(_request(bind="0.0.0.0", host="192.168.1.20:8080", peer="agent"), state)), "a LAN name latches"


def _with_state(request, state):
    request.scope["app"] = __import__("types").SimpleNamespace(state=state)
    return request


def test_the_compose_file_publishes_the_console_where_it_says_it_does():
    """`OPENASSIST_PUBLISHED_BIND` is what `auto` reads in a container: it names the host of the console's literal port, in every file that sets one."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    published = re.search(r'OPENASSIST_PUBLISHED_BIND: "?([^"\n]+)"?', compose)
    assert published, "the console's published bind is not set"
    for path in [root / "docker-compose.yml", *sorted((root / "deploy").glob("journey*.yml"))]:
        for host in re.findall(r'ports: (?:!override )?\["([^:"]+):\d+:8080"\]', path.read_text(encoding="utf-8")):
            assert host == published.group(1), f"{path.name} publishes the console on {host}"


def test_lowering_reauth_loosens_and_raising_it_does_not():
    assert presence.setting_loosens("approvals.reauth", "risky", "off")
    assert presence.setting_loosens("approvals.reauth", "always", "risky")
    assert presence.setting_loosens("approvals.reauth", "risky", "auto") and presence.setting_loosens("approvals.reauth", "auto", "off")
    assert not presence.setting_loosens("approvals.reauth", "off", "auto")
    assert not presence.setting_loosens("approvals.reauth", "off", "risky")
    assert not presence.setting_loosens("approvals.reauth", "off", "always")
    assert presence.card_asks("nonsense", True) and not presence.card_asks("off", True) and presence.card_asks("always", False)


def test_widening_the_new_conversations_mode_asks_for_the_password():
    assert presence.setting_loosens("chat.mode", "accept_edits", "auto")
    assert presence.setting_loosens("chat.mode", "manual", "accept_edits")
    assert not presence.setting_loosens("chat.mode", "auto", "manual")


def _chat(browser, mode: str, headers=None) -> str:
    made = _no_bearer(browser, "POST", "/api/v1/sessions", headers=headers or ORIGIN, json={"mode": mode})
    assert made.status_code in (200, 201), made.text
    return made.json()["id"]


def _set_mode(browser, chat: str, body: dict, headers=None):
    return _no_bearer(browser, "PATCH", f"/api/v1/sessions/{chat}", headers=headers or ORIGIN, json=body)


@pytest.mark.parametrize("level", ["risky", "always"])
def test_widening_a_chats_mode_asks_at_risky_and_always_and_names_the_act(door, monkeypatch, level):
    _reauth(monkeypatch, level)
    browser = _signed_in(door)
    chat = _chat(browser, "manual")
    refused = _set_mode(browser, chat, {"mode": "auto"})
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert refused.json()["detail"] == "Change this chat's mode to Auto"
    assert _set_mode(browser, chat, {"mode": "accept_edits"}).status_code == 403, "Manual to Accept edits widens too"
    assert _no_bearer(browser, "GET", f"/api/v1/sessions/{chat}").json()["mode"] == "manual", "a refusal changes nothing"
    assert _set_mode(browser, chat, {"mode": "auto"}, headers=_with_password()).json()["mode"] == "auto"


def test_narrowing_a_chats_mode_or_renaming_it_never_asks(door, monkeypatch):
    _reauth(monkeypatch, "always")
    browser = _signed_in(door)
    chat = _chat(browser, "auto", headers=_with_password())
    for mode in ("accept_edits", "plan", "manual"):
        assert _set_mode(browser, chat, {"mode": mode}).json()["mode"] == mode
    assert _set_mode(browser, chat, {"mode": "manual", "title": "kept"}).json()["title"] == "kept"


@pytest.mark.parametrize("level", ["risky", "always"])
def test_a_new_chat_named_wider_than_the_default_asks_as_the_patch_does(door, monkeypatch, level):
    _reauth(monkeypatch, level)
    browser = _signed_in(door)
    listed = len(_no_bearer(browser, "GET", "/api/v1/sessions").json())
    refused = _no_bearer(browser, "POST", "/api/v1/sessions", headers=ORIGIN, json={"mode": "auto"})
    assert refused.status_code == 403 and refused.json()["error"] == "presence_required", refused.text
    assert refused.json()["detail"] == "Change this chat's mode to Auto"
    assert len(_no_bearer(browser, "GET", "/api/v1/sessions").json()) == listed, "a refusal makes no chat"
    for mode in ("manual", "plan", "accept_edits", None):
        assert _no_bearer(browser, "POST", "/api/v1/sessions", headers=ORIGIN, json={"mode": mode}).status_code == 201, mode
    assert _no_bearer(browser, "GET", f"/api/v1/sessions/{_chat(browser, 'auto', headers=_with_password())}").json()["mode"] == "auto"


def test_at_off_widening_a_chats_mode_asks_nothing(door, monkeypatch):
    _reauth(monkeypatch, "off")
    browser = _signed_in(door)
    chat = _chat(browser, "manual")
    assert _set_mode(browser, chat, {"mode": "auto"}).json()["mode"] == "auto"


def test_the_mode_rule_reads_widening_by_the_settings_order():
    assert presence.mode_asks("risky", "accept_edits", "auto") and presence.mode_asks("nonsense", "plan", "accept_edits")
    assert not presence.mode_asks("off", "manual", "auto") and not presence.mode_asks("always", "auto", "plan")


def test_allow_for_this_chat_belongs_to_a_card_a_mode_controls(door, db_conn):
    outside = _held_call(db_conn, rule="path-outside-namespace-needs-grant", command="echo x >> ~/.bashrc", trace_id="trace-pm-never", tool="bash")
    refused = door.post(f"/api/v1/approvals/{outside}/decide",
                        json={"content_sha256": shown(door, outside), "approve": True, "scope": "chat"})
    assert refused.status_code == 400 and refused.json()["error"] == "bad_scope", refused.text
    assert _decision(db_conn, outside) is None


@pytest.mark.parametrize("scope", ["chat", "chat-prefix"])
def test_allow_for_this_chat_is_signed_with_its_scope(door, db_conn, scope):
    card = _held_call(db_conn, rule="tainted-turn-asks", command="mkdir -p venv/notes", trace_id=f"trace-pm-{scope}", tool="bash")
    answer = door.post(f"/api/v1/approvals/{card}/decide", json={"content_sha256": shown(door, card), "approve": True, "scope": scope})
    assert answer.status_code == 200, answer.text
    assert db_conn.execute("SELECT scope FROM approvals WHERE id = ?", (card,)).fetchone()[0] == scope
    assert "chat" in presence.GRANT_SCOPES and "chat-prefix" in presence.GRANT_SCOPES


def test_the_mint_states_the_mode_the_owners_request_named(monkeypatch):
    """The one path a widening mode takes to the sentinel: `/turns/begin`, behind the gateway's own bearer, from the console."""
    sent = []
    monkeypatch.setattr(turn_mod.gateway_client, "_standing_bearer", lambda: "the-gateway-bearer")
    monkeypatch.setattr(turn_mod, "_post", lambda path, body, **kw: sent.append((path, body, kw["bearer"])) or {"capability": "cap"})
    turn_mod.begin_turn("trace-mint", session_id="chat-1", owner_text="hi", mode="accept_edits")
    turn_mod.begin_turn("trace-resume", session_id="chat-1")
    turn_mod.begin_turn("trace-plan", session_id="chat-1", mode="plan", plan_approved=True)
    (_, first, bearer), (_, resume, _), (_, plan, _) = sent
    assert bearer == "the-gateway-bearer"
    assert first["mode"] == "accept_edits" and "plan_approved" not in first
    assert "mode" not in resume, "a resume states no mode: the sentinel keeps the trace's binding"
    assert plan["mode"] == "plan" and plan["plan_approved"] is True
