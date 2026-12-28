"""The Telegram channel: its mapping (`adapters/telegram.py`), its transport on `python-telegram-bot` (`adapters/telegram_sdk.py`) against a
Bot API server in this process, the DM-only row and pairing by the deep link. No real token: a live bot is unproven (`STATUS.md`)."""

from __future__ import annotations

import ast
import asyncio
import json
import threading
import time
import urllib.parse
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from core.channels.adapters import telegram_sdk
from core.channels.adapters.telegram import CUSTOM_ID, Button, Note, Refused, Tap, inbound_of
from core.channels.app.host import LocalHost
from core.channels.app.intake import Intake
from core.channels.domain.binding import Binding
from core.channels.domain.inbound import StatusKind
from core.channels.domain.outbound import ChoiceStyle, ErrorKind
from core.channels.domain.platform import BadToken, Secret
from core.channels.domain.refs import ChatKind
from core.channels.registry import TELEGRAM, entry
from tests.channels.telegram_harness import OWNER, TelegramHarness
from tests.deploy.test_smokescreen import _ConnectProxy

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "123456:telegram-test-token-not-a-real-one"
BAD = "999999:a-token-telegram-refuses-not-real"


class BotApi:
    """A Bot API server: `getMe`, one batch of updates, the sends, recorded; a 429 for "slow down" and a 400 for message 999."""

    def __init__(self, updates: list[dict[str, Any]]) -> None:
        self.updates, self.calls = list(updates), []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_POST(self) -> None:
                token, _, method = self.path.removeprefix("/bot").partition("/")
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                status, body = api.answer(token, method, api.params(self.headers.get("Content-Type", ""), raw))
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/bot"

    @staticmethod
    def params(kind: str, raw: bytes) -> dict[str, Any]:
        if kind.startswith("application/json"):
            return dict(json.loads(raw or b"{}"))
        if kind.startswith("multipart/"):
            message = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + kind.encode() + b"\r\n\r\n" + raw)
            return {p.get_param("name", header="content-disposition"): p.get_content() for p in message.iter_parts()}
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}

    def answer(self, token: str, method: str, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.calls.append((method, params))
        if token != TOKEN:
            return 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
        if method == "getMe":
            return 200, {"ok": True, "result": {"id": 7000, "is_bot": True, "first_name": "OpenAssist", "username": "openassist_bot"}}
        if method == "getUpdates":
            batch, self.updates = self.updates, []
            if not batch:
                time.sleep(0.1)
            return 200, {"ok": True, "result": batch}
        if params.get("text") == "slow down":
            return 429, {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 7", "parameters": {"retry_after": 7}}
        if str(params.get("message_id")) == "999":
            return 400, {"ok": False, "error_code": 400, "description": "Bad Request: message to edit not found"}
        if method in ("sendMessage", "editMessageText", "editMessageReplyMarkup"):
            return 200, {"ok": True, "result": {"message_id": 42, "date": 1, "chat": {"id": int(params.get("chat_id", 1)), "type": "private"},
                                                 "text": str(params.get("text", ""))}}
        return 200, {"ok": True, "result": True}

    def close(self) -> None:
        self.server.shutdown()


class Heard:
    def __init__(self) -> None:
        self.notes: list[Note] = []
        self.taps: list[Tap] = []
        self.said: list[tuple[StatusKind, str]] = []

    def message(self, note: Note) -> None:
        self.notes.append(note)

    def tap(self, tap: Tap) -> None:
        self.taps.append(tap)

    def status(self, kind: StatusKind, detail: str) -> None:
        self.said.append((kind, detail))


def _message(chat: dict[str, Any], text: str, message_id: int = 11, **more: Any) -> dict[str, Any]:
    return {"message_id": message_id, "date": 1_700_000_000, "chat": chat, "from": {"id": 1001, "is_bot": False, "first_name": "Robin"},
            "text": text, **more}


DM = {"id": 1001, "type": "private", "first_name": "Robin"}
UPDATES = [
    {"update_id": 1, "message": _message(DM, "/start ABCD2345")},
    {"update_id": 2, "message": _message(DM, "what is on today?", 12, reply_to_message=_message(DM, "earlier", 5))},
    {"update_id": 3, "message": _message({"id": -100777, "type": "supergroup", "title": "g"}, "hello", 13,
                                         sender_chat={"id": -100777, "type": "supergroup", "title": "g"})},
    {"update_id": 4, "callback_query": {"id": "q1", "chat_instance": "c", "data": "oa:n-approve",
                                        "from": {"id": 1001, "is_bot": False, "first_name": "Robin"}, "message": _message(DM, "card", 40)}},
]


def until(check: Any, what: str) -> None:
    for _ in range(300):
        if check():
            return
        time.sleep(0.02)
    raise AssertionError(what)


@pytest.fixture
def bot_api():
    api = BotApi(UPDATES)
    yield api
    api.close()


def test_a_start_names_the_bot_and_polls_the_owners_words_a_group_and_a_press(bot_api):
    heard = Heard()

    async def go() -> None:
        transport = telegram_sdk.PtbTransport(api=bot_api.url)
        me = await transport.start(TOKEN, heard)
        try:
            assert (me.bot_user_id, me.username, me.bot_name) == ("7000", "openassist_bot", "OpenAssist")
            await asyncio.to_thread(until, lambda: len(heard.notes) == 3 and heard.taps, "the poll delivered every update")
        finally:
            await transport.close()

    asyncio.run(go())
    start, reply, group = heard.notes
    assert (start.chat_id, start.author_id, start.private, start.content) == ("1001", "1001", True, "/start ABCD2345")
    assert reply.replied and reply.content == "what is on today?"
    assert not group.private and group.on_behalf, "a message sent as a chat is no user's"
    (tap,) = heard.taps
    assert (tap.data, tap.user_id, tap.chat_id, tap.message_id) == ("oa:n-approve", "1001", "1001", "40")
    assert any(m == "answerCallbackQuery" for m, _ in bot_api.calls), "a press is acknowledged"
    polled = [p for m, p in bot_api.calls if m == "getUpdates"]
    assert polled and set(json.loads(polled[0]["allowed_updates"])) == {"message", "callback_query"}


def test_a_token_telegram_refuses_is_said_plainly_and_never_echoed(bot_api):
    async def go() -> None:
        await telegram_sdk.PtbTransport(api=bot_api.url).start(BAD, Heard())

    with pytest.raises(BadToken) as refused:
        asyncio.run(go())
    assert BAD not in str(refused.value) and BAD not in repr(refused.value)


def test_a_send_is_plain_text_with_no_preview_and_a_card_carries_its_nonce_only(bot_api):
    async def go() -> None:
        transport = telegram_sdk.PtbTransport(api=bot_api.url)
        await transport.start(TOKEN, Heard())
        try:
            assert await transport.send("1001", "<b>not markup</b> https://example.org") == "42"
            await transport.send("1001", "Delete q3.md?", buttons=(Button(CUSTOM_ID + "n-approve", "Approve once", ChoiceStyle.APPROVE),))
            await transport.retire("1001", "42", "Denied")
            await transport.typing("1001")
        finally:
            await transport.close()

    asyncio.run(go())
    sends = [p for m, p in bot_api.calls if m == "sendMessage"]
    assert "parse_mode" not in sends[0] and json.loads(sends[0]["link_preview_options"]) == {"is_disabled": True}
    keyboard = json.loads(sends[1]["reply_markup"])["inline_keyboard"]
    assert keyboard == [[{"text": "Approve once", "callback_data": "oa:n-approve"}]]
    assert [m for m, _ in bot_api.calls if m in ("editMessageReplyMarkup", "sendChatAction")] == ["editMessageReplyMarkup", "sendChatAction"]
    assert sends[2]["text"] == "Denied", "the outcome is said under the card"


def test_a_rate_limit_and_a_missing_message_are_kinds_never_the_sdks_text(bot_api):
    async def go() -> list[Refused]:
        transport = telegram_sdk.PtbTransport(api=bot_api.url)
        await transport.start(TOKEN, Heard())
        got = []
        try:
            for call in (transport.send("1001", "slow down"), transport.edit("1001", "999", "x")):
                with pytest.raises(Refused) as refused:
                    await call
                got.append(refused.value)
        finally:
            await transport.close()
        return got

    limited, missing = asyncio.run(go())
    assert (limited.kind, limited.retry_after_s) == (ErrorKind.RATE_LIMITED, 7)
    assert missing.kind is ErrorKind.NOT_FOUND and "edit" not in str(missing)


def test_the_client_reaches_telegram_only_through_the_declared_proxy():
    """smokescreen is the only way out of the channels service: the SDK tunnels to `api.telegram.org` through it, and a refused tunnel is a
    transient failure, never a direct dial."""
    proxy = _ConnectProxy(("127.0.0.1", 9), refuse=407)

    async def go() -> None:
        await telegram_sdk.PtbTransport(proxy=f"http://127.0.0.1:{proxy.port}").start(TOKEN, Heard())

    try:
        with pytest.raises(Refused) as refused:
            asyncio.run(go())
    finally:
        proxy.close()
    assert refused.value.kind is ErrorKind.TRANSIENT and proxy.targets and set(proxy.targets) == {"api.telegram.org:443"}
    assert set(TELEGRAM.hosts) == {"api.telegram.org"} and TELEGRAM.globs == ()


def test_only_the_sdk_half_imports_the_sdk_and_lazily():
    found = []
    for path in [*(ROOT / "core").rglob("*.py"), *(ROOT / "hostd").rglob("*.py")]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) \
                and node.level == 0 else []
            if any(n == "telegram" or n.startswith("telegram.") for n in names):
                found.append((path.relative_to(ROOT).as_posix(), node in tree.body))
    assert found and {p for p, _ in found} == {"core/channels/adapters/telegram_sdk.py"} and not any(top for _, top in found)


def test_the_deep_link_is_read_as_the_code_and_only_its_payload():
    def said(text: str) -> str:
        return inbound_of(Note("1", "1001", "1001", text)).text

    assert said("/start ABCD2345") == said("/start@openassist_bot ABCD2345") == "ABCD2345"
    assert said("/start") == "/start" and said("start ABCD2345") == "start ABCD2345"
    group = inbound_of(Note("1", "-100777", "1001", "hi", private=False, on_behalf=True))
    assert group.chat.kind is ChatKind.CHANNEL and group.chat.scope_id == "-100777" and group.sender.is_webhook


def test_pairing_by_the_deep_link_binds_the_owner_and_a_group_is_never_enrolled():
    h = TelegramHarness()
    host = LocalHost({"telegram": h.channel}, Intake())

    async def go() -> None:
        await host.connect(Binding("telegram", ""), Secret(TOKEN))
        code = host.pair("telegram")
        h.world.post(OWNER, h.dm, f"/start {code}")
        claim = host.claimed("telegram")
        assert claim is not None and (claim.user_id, claim.chat) == (OWNER.id, h.dm)
        await host.close()

    asyncio.run(go())
    assert TELEGRAM.pair_link.format(application_id="openassist_bot", code="ABCD2345") == "https://t.me/openassist_bot?start=ABCD2345"
    held = entry({"token": TOKEN, "owner_id": OWNER.id}, "telegram")
    assert (held["scope_id"], held["channel_ids"], held["dm"]) == ("", [], True)
    with pytest.raises(ValueError, match="answers your DM alone"):
        entry({"token": TOKEN, "owner_id": OWNER.id, "scope_id": "-100777", "channel_ids": ["-100777"]}, "telegram")

