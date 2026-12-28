"""`/api/v1/channels` (`core/api/v1/channels.py`): Settings' chat channels, relayed to the channels service and hostd in this process."""

from __future__ import annotations

import sys

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import _base
from core.channels import service as service_mod
from core.channels.adapters.discord import PLATFORM
from core.security import vault
from hostd.secrets import CHANNEL_MOUNT
from tests.channels import stack
from tests.doubles import fresh_db, owner_types_the_password
from tests.security.attacks import attack

TOKEN = "channels-api-test-token"
BOT_TOKEN = "discord-BOT-TOKEN-placeholder-that-must-never-reach-a-page"
COOKIE = "channels-test-session"
#: Discord ids are snowflakes, 17 to 20 digits (`core/channels/registry.DISCORD`).
OWNER_ID = "123456789012345678"
ENROL = {"token": BOT_TOKEN, "owner_id": OWNER_ID, "scope_id": "323456789012345678", "channel_ids": ["423456789012345678"], "understood": True}
SAME = {"Origin": "http://testserver"}


@pytest.fixture
def console(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    # A signed-in browser: the cookie `proved_session` verifies. The cookie's own signing is `tests/api/test_account.py`'s subject.
    monkeypatch.setattr(_base, "proved_session", lambda request: "sid" if request.cookies.get("oa-test") == COOKIE else "")
    # THE OWNER TYPED THEIR PASSWORD: an enrolment is a standing permission (rt-31); the step itself is `test_account.py`'s subject.
    monkeypatch.setattr(sys.modules[__name__], "SAME", {**SAME, **owner_types_the_password(monkeypatch)})
    # The service with this build's adapters (none connects here), over an in-process hostd.
    monkeypatch.setenv("OPENASSIST_CHANNELS_URL", "http://channels")
    monkeypatch.setattr(sys.modules["core.api.v1.channels"], "fetch", stack.fetch_as_console(stack.service(service_mod.ADAPTERS)))
    fresh_db(tmp_path / "openassist.db").close()
    yield TestClient(create_app(tmp_path / "openassist.db"))
    vault.named("", "", "")


def browser(client: TestClient, method: str, path: str, **kw):
    """The owner's browser: the session cookie, no bearer."""
    headers = {**SAME, **kw.pop("headers", {}), "Authorization": ""}
    return client.request(method, path, headers=headers, cookies={"oa-test": COOKIE}, **kw)


def bearer(client: TestClient, method: str, path: str, **kw):
    return client.request(method, path, headers={"Authorization": f"Bearer {TOKEN}", **kw.pop("headers", {})}, **kw)


def held() -> dict | None:
    return vault.LocalEncryptedStore().get(CHANNEL_MOUNT, PLATFORM)


@attack("rt-69")
def test_only_the_signed_in_owner_on_this_page_enrols_a_channel(console):
    path = f"/api/v1/channels/{PLATFORM}"
    refused = [
        bearer(console, "PUT", path, json=ENROL),                                                        # the API bearer: a script, the CLI
        bearer(console, "PUT", path, json=ENROL, headers=SAME, cookies={"oa-test": COOKIE}),           # a cookie beside a bearer
        browser(console, "PUT", path, json=ENROL, headers={"Origin": "https://elsewhere.example"}),    # another site's page
        console.request("PUT", path, json=ENROL, headers={**SAME, "Authorization": ""}),               # nobody
    ]
    assert [r.status_code for r in refused] == [403, 403, 403, 401], [r.text for r in refused]
    assert all("owner_not_present" in r.text for r in refused[:2]), "the session gate already refuses another site's page"
    assert held() is None, "a refused enrolment reached the vault"
    got = browser(console, "PUT", path, json={k: v for k, v in ENROL.items() if k != "understood"})
    assert got.status_code == 400 and "understood" in got.text and held() is None


def test_the_owners_enrolment_reaches_the_vault_and_reads_back_as_ids_never_the_token(console):
    got = browser(console, "PUT", f"/api/v1/channels/{PLATFORM}", json=ENROL)
    assert got.status_code == 200, got.text
    assert got.json() == {"platform": PLATFORM, "stored": True}
    entry = held()
    assert entry is not None and entry["token"] == BOT_TOKEN and entry["owner_id"] == OWNER_ID and "understood" not in entry
    listed = bearer(console, "GET", "/api/v1/channels")
    assert listed.status_code == 200, listed.text
    assert PLATFORM in listed.json()["platforms"]
    assert BOT_TOKEN not in json.dumps([got.json(), listed.json()])


def test_a_refusal_names_the_field_and_never_the_token(console):
    got = browser(console, "PUT", f"/api/v1/channels/{PLATFORM}", json={**ENROL, "owner_id": "not an id!"})
    assert got.status_code == 400 and "owner_id" in got.text and BOT_TOKEN not in got.text


def test_forgetting_is_never_gated_and_leaves_nothing_held(console):
    assert browser(console, "PUT", f"/api/v1/channels/{PLATFORM}", json=ENROL).status_code == 200
    got = bearer(console, "DELETE", f"/api/v1/channels/{PLATFORM}")
    assert got.status_code == 200 and got.json()["forgotten"] is True and held() is None


def test_a_platform_name_that_is_not_one_is_a_404_before_the_service(console):
    assert bearer(console, "POST", "/api/v1/channels/..%2Fvault/check").status_code == 404


def test_a_pairing_code_is_minted_for_the_signed_in_owner_alone_and_a_token_alone_is_held_with_nobody_obeyed(console):
    pair = f"/api/v1/channels/{PLATFORM}/pair"
    assert bearer(console, "POST", pair).status_code == 403, "a script minted a pairing code"
    got = browser(console, "POST", pair)
    assert got.status_code == 409 and "Check" in got.text, got.text           # no bot is live in this process to receive one
    got = browser(console, "PUT", f"/api/v1/channels/{PLATFORM}", json={"token": BOT_TOKEN, "understood": True})
    assert got.status_code == 200 and held()["owner_id"] == "" and held()["token"] == BOT_TOKEN, got.text
    got = browser(console, "PUT", f"/api/v1/channels/{PLATFORM}", json={"pair": True, "understood": True})
    assert got.status_code == 409 and "code" in got.text and held()["owner_id"] == "", got.text
    assert bearer(console, "PUT", f"/api/v1/channels/{PLATFORM}", json={"pair": True, "understood": True}).status_code == 403


def test_a_lane_with_no_channels_service_says_so_and_runs_no_pump(console, tmp_path, monkeypatch):
    """The host lane names no channels service: Settings says where chat channels run, Health says it plainly, and nothing waits on a service that is not there."""
    from core.api.v1 import ops

    channels_api = sys.modules["core.api.v1.channels"]
    monkeypatch.delenv("OPENASSIST_CHANNELS_URL")
    got = bearer(console, "GET", "/api/v1/channels").json()
    assert got["available"] == [] and "compose deployment" in got["unavailable"]
    refused = browser(console, "POST", f"/api/v1/channels/{PLATFORM}/check")
    assert refused.status_code == 409 and "compose deployment" in refused.text
    assert channels_api.pump_for(tmp_path / "openassist.db") is None
    row = ops.channel_checks(got)[0]
    assert row["state"] == "ok" and "not deployed on this lane" in row["sentence"]


class _Pump:
    """The console's pump as the routes use it: told of a removal (and whether a reply is streaming), and of an enrolment."""

    def __init__(self, streaming: bool) -> None:
        self.streaming, self.restored_for = streaming, []

    async def forget(self, platform, remove):
        return await remove(self.streaming)

    def restored(self, platform):
        self.restored_for.append(platform)


@pytest.mark.parametrize("streaming", [True, False])
def test_removing_a_channel_tells_the_service_to_keep_its_client_only_while_a_reply_is_streaming(console, monkeypatch, streaming):
    channels_api = sys.modules["core.api.v1.channels"]
    asked: list[str] = []
    real = channels_api.fetch
    monkeypatch.setattr(channels_api, "fetch", lambda path, **kw: (asked.append(path), real(path, **kw))[1])
    pump = _Pump(streaming)
    console.app.state.channel_pump = pump
    assert browser(console, "PUT", f"/api/v1/channels/{PLATFORM}", json=ENROL).status_code == 200
    assert pump.restored_for == [PLATFORM], "an enrolment is not told to the pump"
    got = bearer(console, "DELETE", f"/api/v1/channels/{PLATFORM}")
    assert got.status_code == 200 and got.json()["forgotten"] is True and held() is None
    assert asked[-1] == f"/v1/channels/{PLATFORM}" + ("?drain=true" if streaming else "")
