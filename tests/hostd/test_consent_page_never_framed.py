"""hostd's consent page is a separate origin from the door, so the door's never-framed headers do not
cover it: every page it serves must forbid a foreign page from framing it."""

from __future__ import annotations

import base64
import hashlib
import re

import pytest
from fastapi.testclient import TestClient

from hostd.routes import connectors as connectors_mod
from hostd.server import create_app

NEVER_FRAMED = {"x-frame-options": "DENY", "x-content-type-options": "nosniff", "referrer-policy": "no-referrer"}


@pytest.fixture
def client():
    connectors_mod._PENDING.clear()
    with TestClient(create_app(token="test-bearer")) as c:
        yield c
    connectors_mod._PENDING.clear()


@pytest.mark.parametrize("params,status", [
    ({"error": "access_denied"}, 200),                    # Google's refusal
    ({}, 200),                                            # a link with no code or ticket
    ({"code": "c", "state": "not-minted-here"}, 401),     # a ticket this process never minted
])
def test_every_consent_page_forbids_being_framed(client, params, status):
    page = client.get("/v1/connect/callback", params=params)
    assert page.status_code == status
    assert "text/html" in page.headers["content-type"]
    for header, value in NEVER_FRAMED.items():
        assert page.headers.get(header) == value, header
    # The page runs no script and loads nothing: its CSP allows only its one style, by the hash of the exact text it carries.
    style = re.search(r"<style>(.*?)</style>", page.text, flags=re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    assert page.headers.get("content-security-policy") == (
        f"default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    assert "<script" not in page.text
