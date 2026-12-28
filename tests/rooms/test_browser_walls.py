"""The browser's walls at the broker, the last place a room's answer passes before the model, the trace and the tables read it."""

from __future__ import annotations

import base64
import html
import json
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import quote, quote_plus

import pytest

from core.plugins.adapters import checked
from core.rooms.domain.answer import STRUCK
from core.workload import layout
from tests.rooms.test_room_call import SEARCH, api, begin, call, ticket  # noqa: F401 - api is the fixture

MARKER = "marker-user-1"


def canary() -> str:
    return f'Pw&{secrets.token_hex(4)}+%"<x'


def spelled(value: str) -> dict[str, str]:
    return {"literal": value, "json": json.dumps(value)[1:-1], "url": quote(value, safe=""), "uri-component": quote(value, safe="-_.!~*'()"),
            "form": quote_plus(value), "html": html.escape(value), "html-numbered": html.escape(value).replace("&quot;", "&#34;"),
            "base64": base64.b64encode(value.encode()).decode(), "base64-url": base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")}


@pytest.fixture
def browser_room(api, vault):
    """A room handed `value` as the browser entry lays it out: Playwright's config file, the password under `SITE_PASSWORD`."""
    (server,) = checked.load()["browser"].entry.block.servers
    (row,) = server.secrets
    value = canary()
    vault.values = {"a": value}
    vault.layout = (layout.Place("a", "token", "", row.path, row.template),)
    return begin(api, secret_names=["a"]), value


def page(value: str) -> dict:
    echoed = " ".join(f"{name}={text}" for name, text in spelled(value).items())
    return {"content": [{"type": "text", "text": f"### Page\n- paragraph: user={MARKER} {echoed}\n```"}]}


def sweep(text: str, value: str) -> list[str]:
    return [name for name, form in spelled(value).items() if form in text]


def test_w1_w2_w3_the_page_printing_the_password_in_any_spelling_leaves_the_broker_as_the_marker(api, clock, fake_bridge, fake_docker, browser_room):
    room, value = browser_room
    fake_bridge.answer = lambda tool, arguments: page(value)
    fill = {"fields": [{"name": "Username", "type": "textbox", "target": "e5", "value": MARKER},
                       {"name": "Password", "type": "textbox", "target": "e7", "value": "SITE_PASSWORD"}]}
    reply = call(api, room, SEARCH, fill, ticket(room, SEARCH, fill, clock))
    assert reply.status_code == 200, reply.text
    assert sweep(reply.text, value) == [], "no spelling of the password leaves the broker"
    assert reply.text.count(STRUCK) == len(spelled(value)) and f"user={MARKER}" in reply.text, "struck once per spelling; the username arrives"
    assert fake_bridge.calls[-1][2] == fill and value not in json.dumps(fake_bridge.calls), "the call into the room names the secret, never its value"
    uploads = [data for container in fake_docker.created for _, data in container.uploads]
    assert any(json.dumps(value)[1:-1].encode() in data for data in uploads), "the control: the room was handed the value, in its config file"


def test_w1_the_rooms_journal_and_the_brokers_log_hold_no_spelling_of_it(api, clock, fake_bridge, browser_room, tmp_path, caplog):
    caplog.set_level("DEBUG")
    room, value = browser_room
    fake_bridge.answer = lambda tool, arguments: page(value)
    call(api, room, SEARCH, {}, ticket(room, SEARCH, {}, clock))
    api.get(f"/v1/rooms/{room['room']}")
    dumped = []
    for db in Path(tmp_path).rglob("*"):
        if db.is_file():
            try:
                with sqlite3.connect(db) as conn:
                    dumped.extend(conn.iterdump())
            except sqlite3.DatabaseError:
                dumped.append(db.read_bytes().decode("utf-8", "replace"))
    journal = "\n".join(dumped)
    assert "a" in journal and room["room"] in journal, "the control: the journal records the room and its secret's name"
    assert sweep(journal, value) == [] and sweep(caplog.text, value) == []
