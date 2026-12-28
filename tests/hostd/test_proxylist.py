"""The owner's model hosts reach the vault's proxy through hostd alone, with the account password, and only once their card is approved.

The walls: the rows the proxy may never carry are refused here as the launcher refuses them (`contracts/proxy-hosts.vectors.json`); `PUT`
takes the password and checks it in this process; the proxy's copy holds a host only when the URL the owner saved is the one the approved card
granted; removing it, or forgetting the card, takes it off at once; and no route here opens to a turn.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.security import hoststore
from hostd import proxylist
from hostd.routes import account as account_mod
from hostd.server import ROUTE_SCOPES, create_app

ROOT = Path(__file__).resolve().parents[2]
FULL = "full-token-not-a-real-secret"
PASSWORD = "a-password-not-a-real-one"
URL = "https://llm.example.com/v1"


@pytest.fixture
def lane(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv(proxylist.LIST_ENV, str(tmp_path / "proxylist"))
    account_mod.put("owner", PASSWORD)
    return TestClient(create_app(token=FULL)), tmp_path / "proxylist" / proxylist.LIST_NAME


def _put(client, url=URL, password=PASSWORD, slug="custom"):
    body = {"url": url} | ({"password": password} if password is not None else {})
    return client.put(f"/v1/egress/{slug}", json=body, headers={"Authorization": f"Bearer {FULL}"})


def _carried(copy: Path) -> list[tuple[str, int]]:
    return [(r["host"], r["port"]) for r in json.loads(copy.read_text())["hosts"]] if copy.exists() else []


@pytest.mark.parametrize("vector", json.loads((ROOT / "contracts" / "proxy-hosts.vectors.json").read_text())["vectors"],
                         ids=lambda v: f"{v['scheme']}://{v['host']}:{v['port']}")
def test_hostd_refuses_the_rows_the_launcher_refuses(vector):
    if vector["why"] is None:
        proxylist.check_row(vector["scheme"], vector["host"], vector["port"])
        return
    with pytest.raises(proxylist.Refused) as refused:
        proxylist.check_row(vector["scheme"], vector["host"], vector["port"])
    assert refused.value.code == vector["why"]


def test_no_route_here_opens_to_a_turn():
    scoped = {key: scope for key, scope in ROUTE_SCOPES.items() if key[1].startswith("/v1/egress")}
    assert set(scoped) == {("GET", "/v1/egress"), ("PUT", "/v1/egress/{slug}"), ("DELETE", "/v1/egress/{slug}")}
    assert set(scoped.values()) == {"full"}


@pytest.mark.parametrize("password", [None, "", "not-the-password"])
def test_the_console_bearer_alone_adds_no_host(lane, password):
    client, copy = lane
    answer = _put(client, password=password)
    assert answer.status_code == 403
    assert answer.json()["detail"]["error"] in ("presence_required", "wrong_password")
    assert proxylist.rows() == []
    hoststore.grant("custom", URL, approval_id=1, by="test")
    assert client.get("/v1/egress", headers={"Authorization": f"Bearer {FULL}"}).json()["hosts"] == []
    assert _carried(copy) == []


def test_a_saved_host_is_carried_only_once_its_card_grants_that_url(lane):
    client, copy = lane
    answer = _put(client)
    assert answer.status_code == 200, answer.text
    row = answer.json()["hosts"][0]
    assert (row["slug"], row["url"], row["host"], row["port"], row["listed"]) == ("custom", URL, "llm.example.com", 443, False)
    assert _carried(copy) == []
    hoststore.grant("custom", "https://elsewhere.example.com/v1", approval_id=1, by="test")
    assert proxylist.reconcile() is False
    assert _carried(copy) == []
    hoststore.grant("custom", URL, approval_id=2, by="test")
    assert proxylist.reconcile() is True
    assert _carried(copy) == [("llm.example.com", 443)]
    assert proxylist.reconcile() is False


def test_forgetting_the_card_or_the_host_takes_it_off_at_once(lane):
    client, copy = lane
    hoststore.grant("custom", URL, approval_id=1, by="test")
    assert _put(client).json()["hosts"][0]["listed"] is True
    assert _carried(copy) == [("llm.example.com", 443)]
    hoststore.revoke("custom")
    assert client.get("/v1/egress", headers={"Authorization": f"Bearer {FULL}"}).json()["hosts"][0]["listed"] is False
    assert _carried(copy) == []
    hoststore.grant("custom", URL, approval_id=2, by="test")
    proxylist.reconcile()
    assert client.delete("/v1/egress/custom", headers={"Authorization": f"Bearer {FULL}"}).json()["hosts"] == []
    assert _carried(copy) == []


@pytest.mark.parametrize("url, why", [("http://169.254.169.254/v1", "link-local"), ("http://[fd00::1]:8000/v1", "ipv6"),
                                      ("http://203.0.113.9/v1", "plain-http")])
def test_an_address_the_proxy_never_carries_is_refused_in_words_before_the_password(lane, url, why):
    client, _copy = lane
    answer = _put(client, url=url, password=None)
    assert answer.status_code == 400
    assert answer.json()["detail"]["why"] == why
    assert answer.json()["detail"]["detail"].endswith(".")
    assert proxylist.rows() == []


def test_a_provider_the_catalog_does_not_list_is_refused(lane):
    client, _copy = lane
    assert _put(client, slug="not-a-provider").status_code == 404


def test_replacing_a_providers_endpoint_clears_the_models_chosen_on_it(lane):
    """A model chosen on the old address is not a choice on the new one; the first address the owner types clears nothing."""
    from hostd import chosen

    client, _ = lane
    chosen.change([("custom", "claude/sonnet"), ("openai", "gpt-x")], [], source="pin")
    assert _put(client).status_code == 200
    assert ("custom", "claude/sonnet") in chosen.pairs(), "the first address replaces nothing"
    assert _put(client).status_code == 200
    assert ("custom", "claude/sonnet") in chosen.pairs(), "the same address again is no new endpoint"
    assert _put(client, url="https://other.example.com/v1").status_code == 200
    held = chosen.pairs()
    assert ("custom", "claude/sonnet") not in held and ("openai", "gpt-x") in held
