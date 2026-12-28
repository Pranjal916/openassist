"""The broker's strike reaches a room's secret as a web page hands it back, and the vault keeps no room secret too short to strike."""

from __future__ import annotations

import base64
import html
import json
from urllib.parse import quote, quote_plus

import pytest
from fastapi.testclient import TestClient

from core.rooms.domain.answer import MIN_LENGTH, STRUCK, clean, needles
from hostd.server import create_app
from tests.hostd.test_room_mount_writer import LAUNCH, ROW, type_in
from tests.plugins.store_room import world  # noqa: F401 - fixture
from tests.rooms.test_room_secrets_route import FULL, gateway  # noqa: F401 - harness

#: The characters a URL and HTML spell differently from the literal: `& + % " <`, and a space and a quote.
CANARY = 'Cn&ry+9%x"<zQ7 \'end'


def struck(text: str, secret: str = CANARY) -> tuple[str, dict[str, int]]:
    hits: dict[str, int] = {}
    kept = clean({"content": [{"type": "text", "text": text}]}, needles([secret]), lambda t: (t, {}), hits)
    return kept["content"][0]["text"], hits


def encodeuricomponent(value: str) -> str:
    return quote(value, safe="-_.!~*'()")


@pytest.mark.parametrize("spelled", [
    CANARY, json.dumps(CANARY)[1:-1], quote(CANARY, safe=""), encodeuricomponent(CANARY), quote_plus(CANARY, safe="-_.!~*'()"),
    html.escape(CANARY), html.escape(CANARY, quote=False), html.escape(CANARY).replace("&quot;", "&#34;").replace("&#x27;", "&#39;")],
    ids=["literal", "json", "url", "uri-component", "form", "html", "html-no-quotes", "html-numbered"])
def test_a_page_that_prints_the_password_in_any_spelling_hands_the_model_the_marker(spelled):
    text, hits = struck(f"user=marker-user-1 echo={spelled} done")
    assert spelled not in text and STRUCK in text and hits["secret"] == 1
    assert "user=marker-user-1" in text, "the control: what is not the secret arrives intact"


def b64(value: str, url: bool, padded: bool) -> str:
    raw = (base64.urlsafe_b64encode if url else base64.b64encode)(value.encode()).decode()
    return raw if padded else raw.rstrip("=")


@pytest.mark.parametrize(("url", "padded"), [(False, True), (False, False), (True, True), (True, False)],
                         ids=["standard", "standard-unpadded", "url-safe", "url-safe-unpadded"])
def test_a_base64_echo_is_struck_in_every_alphabet_with_or_without_padding(url, padded):
    secret = "Cn?ry>9~x" + CANARY  # `?`, `>` and `~` put a `/` or `+` in standard base64, so the URL-safe spelling differs
    echoed = b64(secret, url, padded)
    text, hits = struck(f"user=marker-user-1 b64={echoed} done", secret)
    assert echoed not in text and STRUCK in text and hits["secret"] == 1
    assert "user=marker-user-1" in text, "the control: what is not the secret arrives intact"


@pytest.mark.parametrize("url", [False, True], ids=["standard", "url-safe"])
@pytest.mark.parametrize("wrap", ["{}&x=1", "a{}", "ab{}", "user=me&pass={}", "user:{}"],
                         ids=["tail", "offset-1", "offset-2", "form", "basic-auth"])
def test_a_base64_echo_of_the_secret_inside_longer_text_is_struck(wrap, url):
    """Base64 depends on the byte offset mod 3 and on the bytes after."""
    secret = "Cn?ry>9~x" + CANARY
    echoed = b64(wrap.format(secret), url, padded=True)
    text, hits = struck(f"user=marker-user-1 Authorization: Basic {echoed} done", secret)
    before, n = len(wrap.split("{}")[0].encode()), len(secret.encode())
    only_the_secret = echoed[-(-8 * before // 6):8 * (before + n) // 6]  # the characters no byte of the wrapper touches
    assert hits.get("secret") == 1 and only_the_secret not in text and "user=marker-user-1" in text


def test_a_value_with_nothing_to_encode_adds_only_its_base64_beside_itself():
    encoded = [base64.b64encode(b"\0" * k + b"plainvalue123").decode() for k in range(3)]
    found = set(needles(["plainvalue123"])) - {"plainvalue123"}
    assert found and all(any(n in e for e in encoded) for n in found), found


def test_a_secret_of_exactly_the_shortest_length_is_struck():
    text, hits = struck("echo=Ab3$eFg7.", "Ab3$eFg7")
    assert "Ab3$eFg7" not in text and hits["secret"] == 1


def owner() -> TestClient:
    return TestClient(create_app(token=FULL), client=("console", 50000))


@pytest.mark.anonymous
def test_the_vault_keeps_a_plugin_secret_of_the_shortest_length(gateway, world):  # noqa: F811
    world.install(secrets=[ROW], launch=LAUNCH)
    assert type_in("a" * MIN_LENGTH).status_code == 200


@pytest.mark.anonymous
@pytest.mark.parametrize("value", ["tiny", "a" * (MIN_LENGTH - 1), "  1234567  "])
def test_the_vault_keeps_no_plugin_secret_shorter_than_the_strike_reaches(value):
    reply = owner().put("/v1/vault/secret/browser-site-password", headers={"Authorization": f"Bearer {FULL}"}, json={"value": value})
    assert reply.status_code == 400 and f"at least {MIN_LENGTH} characters" in reply.text and value.strip() not in reply.text
