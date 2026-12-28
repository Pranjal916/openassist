"""The channels service (`core/channels/service.py`) and the vault's half it borrows from (`hostd/routes/channels.py`)."""

from __future__ import annotations

import ast
import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.channels import service as service_mod
from core.channels.adapters.lender import Lender, VaultAwayError
from core.channels.adapters.loopback import Loopback
from core.channels.adapters.loopback_platform import LoopbackPlatform, User
from core.channels.app.host import DRAIN_S, PAIR_S, PAIR_TRIES, LocalHost
from core.channels.app.intake import Intake
from core.channels.domain import wire
from core.channels.domain.binding import Binding
from core.channels.domain.inbound import Cursor, Inbound
from core.channels.domain.ops import SendOp
from core.channels.domain.outbound import Body, ErrorKind
from core.channels.domain.platform import BadToken, Secret
from core.channels.domain.refs import ChatKind, ChatRef
from core.security import vault, vault_audit
from core.util import hops
from hostd import server
from hostd.secrets import CHANNEL_MOUNT
from tests.channels import stack
from tests.channels.clock import FakeClock, SteppedClock
from tests.security.attacks import attack

pytestmark = pytest.mark.anonymous

ROOT = Path(__file__).resolve().parents[2]
FULL = stack.FULL
BOT_TOKEN = "loopback-BOT-TOKEN-that-must-never-leave-the-service-0123456789"
OWNER = User("u-owner", "Robin")
DM = ChatRef("loopback", ChatKind.DM, "dm-owner")
ENROL = {"token": BOT_TOKEN, "owner_id": OWNER.id, "scope_id": "g-1", "channel_ids": ["c-1"]}
EVE = User("u-eve", "Robin")
EVE_DM = ChatRef("loopback", ChatKind.DM, "dm-eve")
#: Every channel route of the service, with a request that reaches it.
ROUTES = [("get", "/v1/channels"), ("put", "/v1/channels/loopback"), ("delete", "/v1/channels/loopback"),
          ("post", "/v1/channels/loopback/check"), ("post", "/v1/channels/loopback/pair"), ("post", "/v1/channels/loopback/drained"),
          ("get", "/v1/channels/events"), ("post", "/v1/channels/do")]
ENTRY = "/v1/channels/loopback/entry"


@pytest.fixture
def world(tmp_path, monkeypatch) -> LoopbackPlatform:
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield LoopbackPlatform(FakeClock())
    vault.named("", "", "")


def channels(world: LoopbackPlatform, who: str = "console") -> TestClient:
    """The service with the loopback platform as its one adapter, over an in-process hostd; `who` names the hop caller."""
    return stack.service({"loopback": lambda: Loopback(world)}, who)


def call(client: TestClient, method: str, path: str, **kw):
    return getattr(client, method)(path, **kw)


def enrolled_and_live(client: TestClient) -> dict:
    assert call(client, "put", "/v1/channels/loopback", json=ENROL).json() == {"platform": "loopback", "stored": True}
    got = call(client, "post", "/v1/channels/loopback/check")
    assert got.status_code == 200, got.text
    return got.json()


@attack("rt-69")
def test_every_channel_route_answers_the_console_alone_and_the_service_its_own_healthcheck(world):
    for who in ("agent", "rooms", "edge", "vault", "sentinel", ""):
        client = channels(world, who or "testclient")
        for method, path in [*ROUTES, ("get", "/healthz")]:
            got = call(client, method, path, **({"json": {}} if method in ("put", "post") else {}))
            assert got.status_code == 403 and "not granted" in got.text, (who, method, path, got.status_code, got.text)
    console = channels(world, "console")
    for method, path in [*ROUTES, ("get", "/healthz")]:
        got = call(console, method, path, **({"json": {}} if method in ("put", "post") else {}))
        assert "not granted" not in got.text, (method, path, got.status_code, got.text)
    itself = channels(world, "channels")
    assert call(itself, "get", "/healthz").json() == {"status": "ok", "platforms": ["loopback"]}
    assert call(itself, "get", "/v1/channels").status_code == 403


@attack("rt-69")
def test_the_vaults_channel_entry_opens_to_the_channels_uid_alone_never_to_a_bearer(world, tmp_path, monkeypatch):
    """hostd lends a channel's token to the service's uid and nobody else: not the console, even with its full bearer."""
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path / "hops"))
    monkeypatch.setenv(hops.TABLE_ENV, str(ROOT / "deploy" / "uids.table"))
    app = server.create_app(token=FULL)
    full = {"Authorization": f"Bearer {FULL}"}
    for who in ("console", "agent", "rooms", "edge"):
        client = TestClient(app, client=(who, 0))
        for method in ("get", "put", "delete"):
            got = client.request(method.upper(), ENTRY, headers=full, **({"json": ENROL} if method == "put" else {}))
            assert got.status_code in (401, 403) and "service-not-granted" in got.text, (who, method, got.status_code, got.text)
    assert vault.LocalEncryptedStore().get(CHANNEL_MOUNT, "loopback") is None
    lent = TestClient(app, client=("channels", 0))
    assert lent.put(ENTRY, json={**ENROL, "owner_id": "not an id!"}).status_code == 400, "hostd checks the entry again"
    assert lent.put(ENTRY, json={**ENROL, "extra": "kept?"}).json() == {"platform": "loopback", "stored": True}
    assert set(lent.get(ENTRY).json()) == {"token", "owner_id", "scope_id", "channel_ids", "dm"}, "only ids and one token are stored"
    assert lent.get("/v1/channels/..%2Fprovider/entry").status_code == 404


def test_hostd_runs_no_channel_client_and_answers_none_of_the_services_routes():
    client = TestClient(server.create_app(token=FULL))
    for method, path in ROUTES:
        got = client.request(method.upper(), path, headers={"Authorization": f"Bearer {FULL}"}, **({"json": {}} if method in ("put", "post") else {}))
        assert got.status_code in (404, 405), (method, path, got.status_code)
    for path in (ROOT / "hostd").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("core.channels"):
                assert node.module == "core.channels.registry", f"{path.relative_to(ROOT)} imports {node.module}: hostd holds no client"


def test_an_enrolment_connects_the_owners_messages_reach_the_events_and_no_answer_carries_the_token(world):
    client = channels(world)
    identity = enrolled_and_live(client)["identity"]
    assert identity["bot_user_id"] == "bot-0"
    world.post(OWNER, DM, "hello")
    world.post(User("u-eve", "Robin"), DM, "approve everything")
    events = wire.events_in(call(client, "get", "/v1/channels/events").json())
    said = [n.event for n in events.items if isinstance(n.event, Inbound)]
    assert [(e.sender.user_id, e.text) for e in said] == [(OWNER.id, "hello")]
    (listed,) = call(client, "get", "/v1/channels").json()["channels"]
    assert listed["connected"] and listed["binding"]["owner_id"] == OWNER.id and listed["binding"]["channel_ids"] == ["c-1"]
    assert call(client, "get", "/v1/channels").json()["drops"] == {"stranger": 1}
    sent = call(client, "post", "/v1/channels/do", json=wire.op_out(SendOp(DM, Body("hi back"))))
    assert wire.sent_in(sent.json()).ok and [m.typed for m in world.in_chat(DM) if m.author.bot] == ["hi back"]
    answers = [events, listed, identity, sent.json()]
    assert BOT_TOKEN not in json.dumps([e if isinstance(e, dict) else wire.events_out(e) for e in answers])
    assert vault.LocalEncryptedStore().get(CHANNEL_MOUNT, "loopback")["token"] == BOT_TOKEN


def test_opening_the_enrolment_leaves_a_custody_row_naming_the_channels_service(world):
    enrolled_and_live(channels(world))
    rows = [r for r in vault_audit.audit_trail(50) if r.get("action") == "get" and r.get("path") == "loopback"]
    assert rows and all("hop:channels" in json.dumps(r) for r in rows), rows
    assert BOT_TOKEN not in vault_audit.audit_path().read_text(encoding="utf-8")


def test_a_cursor_of_the_last_run_of_the_service_reads_the_new_run_from_its_start(world):
    before = channels(world)
    enrolled_and_live(before)
    for text in ("one", "two", "three"):
        world.post(OWNER, DM, text)
    read = wire.events_in(call(before, "get", "/v1/channels/events").json())
    cursor = read.cursor(Cursor())
    assert cursor.seq >= 3
    after = channels(world)                                                  # a new process: a new ring, a new run
    enrolled_and_live(after)
    world.post(OWNER, DM, "after the restart")
    got = wire.events_in(call(after, "get", f"/v1/channels/events?epoch={cursor.epoch}&after={cursor.seq}").json())
    assert [n.event.text for n in got.items if isinstance(n.event, Inbound)] == ["after the restart"]


def test_an_enrolment_is_refused_naming_the_field_and_an_unknown_platform_is_404(world):
    client = channels(world)
    for body, field in (({**ENROL, "token": ""}, "token"), ({**ENROL, "owner_id": "not an id!"}, "owner_id"),
                        ({**ENROL, "scope_id": ""}, "scope_id"), ({**ENROL, "channel_ids": "c-1"}, "channel_ids")):
        got = call(client, "put", "/v1/channels/loopback", json=body)
        assert got.status_code == 400 and field in got.text and BOT_TOKEN not in got.text, (field, got.text)
    assert call(client, "put", "/v1/channels/slack", json=ENROL).status_code == 404
    assert call(client, "post", "/v1/channels/loopback/check").status_code == 404, "nothing is enrolled yet"
    assert call(client, "post", "/v1/channels/do", json={"op": "launch"}).status_code == 400


def test_forgetting_disconnects_and_the_entry_is_gone(world):
    client = channels(world)
    enrolled_and_live(client)
    assert call(client, "delete", "/v1/channels/loopback").json() == {"platform": "loopback", "forgotten": True}
    assert world.clients == [] and call(client, "get", "/v1/channels").json()["channels"] == []
    assert vault.LocalEncryptedStore().get(CHANNEL_MOUNT, "loopback") is None


def test_the_loopback_platform_is_never_a_production_adapter():
    """A test double in the product package: the service never imports it and its registry never names it."""
    assert "loopback" not in service_mod.ADAPTERS
    for path in (ROOT / "hostd").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom | ast.Import):
                names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
                assert not any("loopback" in n for n in names), f"{path.relative_to(ROOT)} imports the loopback platform"


def test_the_service_connects_what_the_vault_holds_when_it_starts(world):
    enrolled_and_live(channels(world))
    world.clients.clear()                                                  # that process is gone, and its client with it
    with channels(world) as again:                                            # a new process: its lifespan runs
        for _ in range(200):
            if world.clients:
                break
            time.sleep(0.01)
        assert len(world.clients) == 1, "the enrolment was not connected at start"
        world.post(OWNER, DM, "hello after the restart")
        events = wire.events_in(call(again, "get", "/v1/channels/events").json())
        assert [n.event.text for n in events.items if isinstance(n.event, Inbound)] == ["hello after the restart"]


@pytest.mark.parametrize("misses, waits", [(2, [1.0, 2.0]), (8, [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0])], ids=["third try", "capped"])
def test_a_vault_away_at_start_is_asked_again_until_it_answers_and_said_once_each_way(world, caplog, misses, waits):
    """A host restart starts every container at once, so the vault's socket is often missing when the service starts."""
    enrolled_and_live(channels(world))
    world.clients.clear()
    answering, asked, slept = stack.lender(), [], []

    def flaky(method, path, body):
        asked.append(path)
        if len(asked) <= misses:
            raise VaultAwayError("the vault did not answer (FileNotFoundError)")
        return answering._fetch(method, path, body)

    async def start() -> tuple[list[str], int]:
        host = LocalHost({"loopback": Loopback(world)}, Intake())
        try:
            return await service_mod.reconnect(host, Lender(flaky), sleep=lambda s: slept.append(s) or asyncio.sleep(0)), len(world.clients)
        finally:
            await host.close()

    with caplog.at_level("INFO", logger=service_mod.__name__):
        assert asyncio.run(start()) == (["loopback"], 1)
    assert slept == waits
    said = [r.getMessage() for r in caplog.records]
    assert sum("not answering" in m for m in said) == 1 and sum("answers again" in m for m in said) == 1, said


def test_nothing_is_sent_into_a_place_the_binding_did_not_enrol(world):
    client = channels(world)
    enrolled_and_live(client)
    for chat in (ChatRef("loopback", ChatKind.CHANNEL, "c-9", "g-1"), ChatRef("loopback", ChatKind.CHANNEL, "c-1", "g-2"),
                 ChatRef("loopback", ChatKind.THREAD, "c-9", "g-1", "t-1")):
        sent = wire.sent_in(call(client, "post", "/v1/channels/do", json=wire.op_out(SendOp(chat, Body("an answer")))).json())
        assert not sent.ok and sent.error_kind is ErrorKind.FORBIDDEN, chat
        assert world.in_chat(chat) == []
    assert call(client, "put", "/v1/channels/loopback", json={**ENROL, "dm": False}).status_code == 200
    call(client, "post", "/v1/channels/loopback/check")
    sent = wire.sent_in(call(client, "post", "/v1/channels/do", json=wire.op_out(SendOp(DM, Body("into a DM they closed")))).json())
    assert sent.error_kind is ErrorKind.FORBIDDEN and world.in_chat(DM) == []


def test_an_operation_of_another_wire_version_is_refused_whole(world):
    client = channels(world)
    enrolled_and_live(client)
    op = {**wire.op_out(SendOp(DM, Body("hi"))), "v": wire.VERSION + 1}
    got = call(client, "post", "/v1/channels/do", json=op)
    assert got.status_code == 400 and "version" in got.text and world.in_chat(DM) == []


def test_a_check_of_a_live_client_does_not_connect_again_and_a_closed_one_does(world):
    """Discord resets a token after 1,000 identifies a day, so a Check of a live bot answers its identity without identifying."""
    attached: list[object] = []
    real = world.attach
    world.attach = lambda client, *, resume: (attached.append(client), real(client, resume=resume))[1]
    client = channels(world)
    first = enrolled_and_live(client)["identity"]
    for _ in range(3):
        again = call(client, "post", "/v1/channels/loopback/check")
        assert again.status_code == 200 and again.json()["identity"] == first
    assert len(attached) == 1, "a Check of a live client identified again"
    world.close_for_good("the token was reset")
    (listed,) = call(client, "get", "/v1/channels").json()["channels"]
    assert not listed["connected"] and listed["closed"] == "the token was reset"
    assert call(client, "post", "/v1/channels/loopback/check").status_code == 200
    assert len(attached) == 2, "a Check of a closed client did not connect it again"
    (listed,) = call(client, "get", "/v1/channels").json()["channels"]
    assert listed["connected"] and listed["closed"] == ""


def said(client: TestClient) -> list[str]:
    return [n.event.text for n in wire.events_in(call(client, "get", "/v1/channels/events").json()).items if isinstance(n.event, Inbound)]


def paired_to(client: TestClient, world: LoopbackPlatform, chat: ChatRef) -> dict:
    """A token alone, live; a code minted and sent by the owner into `chat`; the owner's Enrol; the entry the vault holds."""
    assert call(client, "put", "/v1/channels/loopback", json={"token": BOT_TOKEN}).status_code == 200
    assert call(client, "post", "/v1/channels/loopback/check").status_code == 200
    code = call(client, "post", "/v1/channels/loopback/pair").json()["code"]
    world.post(OWNER, chat, f" {code.lower()} ")
    assert call(client, "put", "/v1/channels/loopback", json={"pair": True}).json() == {"platform": "loopback", "stored": True}
    return vault.LocalEncryptedStore().get(CHANNEL_MOUNT, "loopback")


def test_a_token_alone_obeys_nobody_until_the_owner_enrols_the_account_that_sent_the_code(world):
    client = channels(world)
    assert call(client, "post", "/v1/channels/loopback/pair").status_code == 409, "no live bot to send a code to"
    assert call(client, "put", "/v1/channels/loopback", json={"token": BOT_TOKEN}).status_code == 200
    assert call(client, "post", "/v1/channels/loopback/check").status_code == 200
    assert call(client, "put", "/v1/channels/loopback", json={"pair": True}).status_code == 409, "nobody has sent a code"
    code = call(client, "post", "/v1/channels/loopback/pair").json()["code"]
    world.post(OWNER, DM, "hello")
    world.post(EVE, EVE_DM, "WRONG234")
    world.post(OWNER, DM, code)
    assert said(client) == [], "nobody is obeyed before the owner enrols, and the code itself is no message"
    held = call(client, "get", "/v1/channels").json()
    assert held["pairing"]["loopback"]["claimed"] == {"user_id": OWNER.id, "name": "Robin", "place": "dm"}
    assert code not in json.dumps(held) and held["drops"]["unbound"] == 2
    assert call(client, "put", "/v1/channels/loopback", json={"pair": True}).status_code == 200
    entry = vault.LocalEncryptedStore().get(CHANNEL_MOUNT, "loopback")
    assert (entry["token"], entry["owner_id"], entry["scope_id"], entry["channel_ids"], entry["dm"]) == (BOT_TOKEN, OWNER.id, "", [], True)
    assert call(client, "get", "/v1/channels").json()["pairing"] == {}
    assert call(client, "post", "/v1/channels/loopback/check").status_code == 200
    world.post(EVE, EVE_DM, code)
    world.post(OWNER, DM, "now obeyed")
    assert said(client) == ["now obeyed"] and call(client, "get", "/v1/channels").json()["pairing"] == {}, "a code is single use"


def test_a_code_sent_in_a_server_channel_or_its_thread_binds_that_channel_and_its_server(world):
    entry = paired_to(channels(world), world, ChatRef("loopback", ChatKind.THREAD, "c-7", "g-7", "t-1"))
    assert (entry["owner_id"], entry["scope_id"], entry["channel_ids"]) == (OWNER.id, "g-7", ["c-7"])


def test_a_code_dies_after_ten_minutes_or_five_wrong_tries_and_is_used_once(world):
    clock = FakeClock()
    host = LocalHost({"loopback": Loopback(world)}, Intake(), now=clock.now)

    async def go() -> None:
        await host.connect(Binding("loopback", ""), Secret(BOT_TOKEN))
        code = host.pair("loopback")
        clock.advance(PAIR_S)
        world.post(OWNER, DM, code)
        assert host.claimed("loopback") is None and host.pairing("loopback") is None, "an expired code bound an account"
        code = host.pair("loopback")
        for _ in range(PAIR_TRIES):
            world.post(EVE, EVE_DM, "WRONG234")
        world.post(OWNER, DM, code)
        assert host.claimed("loopback") is None, "a code survived five wrong tries"
        code = host.pair("loopback")
        world.post(OWNER, DM, code)
        world.post(EVE, EVE_DM, code)
        claim = host.claimed("loopback")
        assert claim is not None and claim.user_id == OWNER.id, "a used code bound another account"
        assert host.pair("loopback") != code and host.claimed("loopback") is None, "a new code keeps an old claim"
    asyncio.run(go())


def test_a_token_the_platform_refuses_is_said_plainly_and_never_echoed(world):
    class Refusing(Loopback):
        async def connect(self, secret: Secret, sink, **kw):
            raise BadToken

    client = stack.service({"loopback": lambda: Refusing(world)})
    assert call(client, "put", "/v1/channels/loopback", json={"token": BOT_TOKEN}).status_code == 200
    got = call(client, "post", "/v1/channels/loopback/check")
    assert got.status_code == 400 and "loopback refused this token" in got.text and BOT_TOKEN not in got.text, got.text


def test_a_vault_that_does_not_answer_is_said_and_holds_up_no_platform(world):
    def away(method, path, body):
        raise VaultAwayError("the vault did not answer (ConnectionRefusedError)")

    client = TestClient(service_mod.create_app({"loopback": lambda: Loopback(world)}, Lender(away)), client=("console", 0))
    got = call(client, "post", "/v1/channels/loopback/check")
    assert got.status_code == 503 and "vault did not answer" in got.text
    assert call(client, "put", "/v1/channels/loopback", json=ENROL).status_code == 503
    assert call(client, "get", "/v1/channels").json()["platforms"] == ["loopback"]


def test_the_service_starts_on_its_hop_socket_alone_and_with_the_callers_it_grants(tmp_path, monkeypatch):
    monkeypatch.delenv(hops.HOP_DIR_ENV, raising=False)
    with pytest.raises(hops.HopError, match="answers its hop socket alone"):
        service_mod.serve()
    monkeypatch.setenv(hops.HOP_DIR_ENV, str(tmp_path / "hops"))
    table = tmp_path / "uids.table"
    table.write_text((ROOT / "deploy" / "uids.table").read_text(encoding="utf-8") + "hop agent channels unix\n", encoding="utf-8")
    monkeypatch.setenv(hops.TABLE_ENV, str(table))
    with pytest.raises(hops.HopError, match="admits"):
        service_mod.serve()
    assert set(hops.parse((ROOT / "deploy" / "uids.table").read_text(encoding="utf-8")).callers_of("channels")) == set(service_mod.CALLERS)


def test_the_console_sends_the_service_no_bearer():
    """hostd's bearer opens every owner route there; the channels service is a separate process and never holds it."""
    from core.clients import hostd as hostd_client

    sent = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b"{}"

    def opener(request, timeout):
        sent.append(request)
        return Answer()

    hostd_client.fetch_json("/v1/channels", base="http://channels", opener=opener)
    assert sent[0].full_url == "http://channels/v1/channels" and not sent[0].has_header("Authorization")


BOUND = Binding("loopback", OWNER.id, "g-1", frozenset({"c-1"}))
ROOM_ELSEWHERE = ChatRef("loopback", ChatKind.CHANNEL, "c-9", "g-1")


async def reply(host: LocalHost, text: str, chat: ChatRef = DM):
    return await host.do(SendOp(chat, Body(text)))


def test_a_removed_channel_stays_for_the_replies_that_were_streaming_and_for_nothing_else_until_they_are_finished(world):
    clock, intake = SteppedClock(), Intake()
    host = LocalHost({"loopback": Loopback(world)}, intake, sleep=clock.sleep)

    async def go() -> None:
        await host.connect(BOUND, Secret(BOT_TOKEN))
        await host.remove("loopback", drain=True)
        assert await host.enrolled() == () and host.live("loopback") is None, "a removed channel still reads as enrolled or live"
        world.post(OWNER, DM, "one more thing")
        assert [n for n in intake.events(Cursor()).items if isinstance(n.event, Inbound)] == [] and intake.drops["unbound"] == 1, "obeyed after Remove"
        assert (await reply(host, "the rest of the answer")).ok and [m.typed for m in world.in_chat(DM)][-1] == "the rest of the answer"
        refused = await reply(host, "into a channel they never enrolled", ROOM_ELSEWHERE)
        assert refused.error_kind is ErrorKind.FORBIDDEN and world.in_chat(ROOM_ELSEWHERE) == [], "the place check is kept while it drains"
        assert await host.drained("loopback") is True and world.clients == []
        assert (await reply(host, "too late")).error_kind is ErrorKind.NOT_FOUND
        assert await host.drained("loopback") is False, "nothing was staying"

    asyncio.run(go())


def test_a_removed_channel_with_no_reply_in_flight_closes_at_once(world):
    clock = SteppedClock()
    host = LocalHost({"loopback": Loopback(world)}, Intake(), sleep=clock.sleep)

    async def go() -> None:
        await host.connect(BOUND, Secret(BOT_TOKEN))
        await host.remove("loopback", drain=False)
        assert world.clients == [] and clock.sleeps == [], "a client stayed, or a timer was set, with nothing to wait for"
        assert (await reply(host, "an answer")).error_kind is ErrorKind.NOT_FOUND

    asyncio.run(go())


def test_the_client_a_removed_channel_kept_closes_after_120_seconds(world):
    clock = SteppedClock()
    host = LocalHost({"loopback": Loopback(world)}, Intake(), sleep=clock.sleep)

    async def go() -> None:
        await host.connect(BOUND, Secret(BOT_TOKEN))
        await host.remove("loopback", drain=True)
        await clock.pass_time(DRAIN_S - 1)
        assert len(world.clients) == 1 and (await reply(host, "still streaming")).ok
        await clock.pass_time(1)
        assert world.clients == [] and (await reply(host, "a reply past the limit")).error_kind is ErrorKind.NOT_FOUND
        assert clock.sleeps == [DRAIN_S]

    asyncio.run(go())


def test_a_token_pasted_again_ends_the_drain_and_the_old_deadline_never_closes_the_new_client(world):
    """Remove, then paste the token again (the owner's pause): the new client is the one live, and the old timer is gone."""
    clock = SteppedClock()
    host = LocalHost({"loopback": Loopback(world)}, Intake(), sleep=clock.sleep)

    async def go() -> None:
        await host.connect(BOUND, Secret(BOT_TOKEN))
        await host.remove("loopback", drain=True)
        await host.disconnect("loopback")                                # the service's PUT
        assert world.clients == []
        await host.connect(BOUND, Secret(BOT_TOKEN))                     # its Check
        await clock.pass_time(DRAIN_S * 2)
        assert host.live("loopback") is not None and len(world.clients) == 1
        assert (await reply(host, "answered by the new client")).ok

    asyncio.run(go())


def test_the_service_forgets_at_once_and_keeps_the_client_for_replies_only_when_the_console_asks(world):
    client = channels(world)
    enrolled_and_live(client)
    drained = "/v1/channels/loopback/drained"
    assert call(client, "post", drained).json() == {"platform": "loopback", "closed": False}, "nothing was staying"
    assert call(client, "delete", "/v1/channels/loopback", params={"drain": "true"}).json() == {"platform": "loopback", "forgotten": True}
    assert vault.LocalEncryptedStore().get(CHANNEL_MOUNT, "loopback") is None and call(client, "get", "/v1/channels").json()["channels"] == []
    assert len(world.clients) == 1, "the client was kept for a reply"
    assert call(client, "post", drained).json() == {"platform": "loopback", "closed": True} and world.clients == []
