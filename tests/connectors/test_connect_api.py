"""The browser's route to a consent flow, at core's edge."""

from __future__ import annotations

import inspect
import json
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import connect as connect_mod
from core.plugins.connectors import manifest as manifest_mod
from core.plugins.connectors import setup as setup_mod
from core.clients import hostd as hostd_client
from tests.doubles import fresh_db, google_consents


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "connect-test-token")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return TestClient(create_app(path))


@pytest.fixture()
def auth():
    return {"Authorization": "Bearer connect-test-token"}


@pytest.fixture()
def connected(monkeypatch):
    """hostd answering, with the Google consent connected."""
    monkeypatch.setattr(hostd_client, "connector_status", lambda: {
        "google": {"connected": True, "connected_ms": 1787000000000,
                  "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
                  "account": "owner@example.test", "client_configured": True}})


@pytest.mark.parametrize("method,path", [
    ("get", "/api/v1/connect/status"),
    ("post", "/api/v1/connect/google/start"),
    ("post", "/api/v1/connect/google/disconnect"),
])
@pytest.mark.anonymous
def test_every_connect_route_needs_the_bearer(client, method, path):
    """It answers "which outside accounts is the owner signed in to" by asking another process."""
    assert getattr(client, method)(path).status_code == 401


def test_the_card_gets_the_whole_manifest_and_not_a_selection(client, auth, connected):
    """ADR-007's second decision, one layer down."""
    body = client.get("/api/v1/connect/status", headers=auth).json()
    google = next(item for item in body["items"] if item["slug"] == "google")
    for field in manifest_mod.REQUIRED:
        assert field in google["manifest"], (
            f"{field!r} is a field the owner is asked to agree to and it never left the "
            f"server. A card that renders a blank there asks for a shorter promise.")
    assert google["manifest"]["scope_means"], "the one sentence the card leads with is empty"


def test_the_card_can_name_the_account_hostd_says_it_reached(client, auth, connected):
    """hostd's `status()` carries `account` beside `connected` and `connected_ms`."""
    body = client.get("/api/v1/connect/status", headers=auth).json()
    google = next(item for item in body["items"] if item["slug"] == "google")
    assert google["live"]["account"] == "owner@example.test"


def test_the_setup_card_the_page_shows_is_the_one_the_command_prints(client, auth, connected):
    """ONE definition of the fifteen minutes, shown on two surfaces."""
    body = client.get("/api/v1/connect/status", headers=auth).json()
    assert body["setup"] == setup_mod.setup_card(
        callback_uri="http://testserver/api/v1/connect/callback", page=True)
    assert "{redirect_uri}" not in body["setup"], 'the card reached the page with its substitutions unfilled'
    assert "http://testserver/api/v1/connect/callback" in body["setup"]


def test_the_pages_card_differs_from_the_terminals_only_in_step_5_which_names_the_form_and_no_file(client, auth, connected):
    """A page that printed the terminal's step 5 named a `.env` path inside the console's container and a command nobody on a page can
    run. The page's card names the Settings form that hands the two values to hostd; every other line is the terminal's."""
    page = client.get("/api/v1/connect/status", headers=auth).json()["setup"]
    terminal = setup_mod.setup_card(callback_uri="http://testserver/api/v1/connect/callback")
    assert "Settings › Security" in page and "Connect Google" in page
    assert ".env" not in page.split("  5.")[1].split("The client secret")[0] and "openassist hostd" not in page
    assert page.split("  5.")[0] == terminal.split("  5.")[0].replace("`", ""), "steps 1 to 4 are the terminal's, word for word"
    after = "The client secret is NOT"
    assert page.split(after)[1].split("Then:")[0] == terminal.split(after)[1].split("Then:")[0]
    assert "`" not in page and "openassist connect" not in page, "a page names no command and no code mark"


def test_the_callback_address_is_the_origin_the_request_arrived_on(client, auth):
    """A trailing slash on a base URL becomes a double slash in the path composed from it."""

    class _Req:
        base_url = "http://127.0.0.1:8000/"

    assert connect_mod._callback_uri(_Req()) == "http://127.0.0.1:8000/api/v1/connect/callback"


def test_a_boundary_that_is_not_answering_is_a_third_state_not_a_disconnection(
        client, auth, monkeypatch):
    """hostd being down is not the same as a connector being disconnected."""
    def _down():
        raise hostd_client.HostdUnavailable("hostd is not reachable at http://127.0.0.1:1")

    monkeypatch.setattr(hostd_client, "connector_status", _down)
    answer = client.get("/api/v1/connect/status", headers=auth)

    assert answer.status_code == 200, "one unknown field blanked the whole screen"
    body = answer.json()
    assert body["hostd_reachable"] is False
    google = next(item for item in body["items"] if item["slug"] == "google")
    assert google["live"]["known"] is False
    assert google["manifest"]["name"] == "Google Workspace", "the consent card lost its content too"


def test_the_status_answer_carries_no_credential(client, auth, connected):
    """The seam, restated where a new field could break it: core asks for DATA and hostd attaches the token."""
    blob = json.dumps(client.get("/api/v1/connect/status", headers=auth).json())
    for word in ("refresh_token", "client_secret", "access_token", "1//", "ya29"):
        assert word not in blob


def _consent_link(slug: str, extra: tuple[str, ...] = ()) -> str:
    """The link hostd hands back: Google's authorize endpoint, asking for the consent manifest's scopes (and `extra`)."""
    scopes = (*manifest_mod.load(slug).scopes, *extra)
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({"client_id": "c", "scope": " ".join(scopes)})


def test_a_link_that_asks_google_for_a_scope_the_consent_does_not_name_is_withheld_from_the_page(client, auth, monkeypatch):
    """The page is sent where the link says, so a link hostd built from another manifest than the one the owner read is not passed on."""
    monkeypatch.setattr(hostd_client, "connector_start", lambda slug, *, redirect_uri="": {
        "slug": slug, "url": _consent_link(slug, ("https://www.googleapis.com/auth/drive",)), "expires_in_s": 600.0})
    answer = client.post("/api/v1/connect/google/start", headers=auth)
    assert answer.status_code == 502 and answer.json()["error"] == "link_differs"
    assert "drive" in answer.json()["hint"] and "accounts.google.com" not in answer.text


def test_no_google_project_yet_reaches_the_page_as_a_setup_step(client, auth, monkeypatch):
    """`503 no_oauth_client` means the owner has not done the fifteen Google Cloud Console minutes yet."""
    def _refuse(slug, *, redirect_uri=""):
        raise hostd_client.HostdRefused(
            "hostd answered 503", status=503,
            detail={"error": "no_oauth_client", "hint": "set SOME_NAME and SOME_SECRET"})

    monkeypatch.setattr(hostd_client, "connector_start", _refuse)
    answer = client.post("/api/v1/connect/google/start", headers=auth)

    assert answer.status_code == 503, "the setup step was flattened into a failure"
    # `{error, detail, hint}` at the top level: the app normalises every refusal into one
    # shape (core/api/door.py), so a nested `detail` object is flattened before it reaches a page.
    assert answer.json()["error"] == "no_oauth_client", (
        "the page got a sentence to substring-match instead of the word hostd sent")
    # THE HINT TRAVELS WHOLE, which is what this arm is about — not what it says.
    assert answer.json()["hint"] == "set SOME_NAME and SOME_SECRET", "hostd's sentence was rewritten on the way through"


def test_a_flow_that_starts_is_told_where_the_browser_goes(client, auth, monkeypatch):
    """The URL is RETURNED, not redirected to: a 303 from an XHR is followed by the fetch, not by the window."""
    seen = {}

    def _start(slug, *, redirect_uri=""):
        seen["slug"], seen["redirect_uri"] = slug, redirect_uri
        return {"slug": slug, "url": _consent_link(slug), "expires_in_s": 600.0}

    monkeypatch.setattr(hostd_client, "connector_start", _start)
    body = client.post("/api/v1/connect/google/start", headers=auth).json()

    assert body["url"].startswith("https://accounts.google.com/")
    assert seen["slug"] == "google"
    assert seen["redirect_uri"] == "http://testserver/api/v1/connect/callback", (
        "Google was not told to come back to this door, so the browser would be sent to a "
        "port it cannot reach")


def test_the_page_cannot_choose_where_google_sends_the_browser(client, auth, monkeypatch):
    """The callback address is derived from the request's own origin and there is no field for it."""
    seen = {}
    monkeypatch.setattr(hostd_client, "connector_start", lambda slug, *, redirect_uri="":
                        seen.update(redirect_uri=redirect_uri) or {"url": _consent_link(slug), "slug": slug})

    client.post("/api/v1/connect/google/start", headers=auth,
                json={"redirect_uri": "http://evil.example.com/steal"})

    assert "evil.example.com" not in seen["redirect_uri"]


def test_an_unknown_connector_is_refused_here_and_says_which_names_are_real(client, auth):
    """Refused before hostd is troubled."""
    answer = client.post("/api/v1/connect/nosuch/start", headers=auth)
    assert answer.status_code == 404
    assert answer.json()["error"] == "no_such_connector"
    assert "google" in answer.json()["hint"]


def test_a_boundary_that_is_down_does_not_report_a_disconnection(client, auth, monkeypatch):
    """A disconnect that could not reach hostd revoked nothing, and the credential is still where it was."""
    def _down(slug, *, acknowledge=False):
        raise hostd_client.HostdUnavailable("hostd is not reachable at http://127.0.0.1:1")

    monkeypatch.setattr(hostd_client, "connector_disconnect", _down)
    answer = client.post("/api/v1/connect/google/disconnect", headers=auth)

    assert answer.status_code == 503
    assert answer.json()["error"] == "hostd_unreachable"
    assert "still where it was" in answer.json()["hint"]


def test_a_throwaway_instance_may_not_revoke_the_machines_real_grant(client, auth, monkeypatch):
    """AN INSTANCE ISOLATES ITS DATA AND NOT ITS CREDENTIALS, and nothing said so."""
    monkeypatch.delenv("OPENASSIST_HOST_ADAPTER_URL", raising=False)
    monkeypatch.delenv("OPENASSIST_HOSTD_URL", raising=False)
    monkeypatch.delenv("OPENASSIST_ALLOW_SHARED_BOUNDARY", raising=False)

    def _boom(slug, *, acknowledge=False):
        raise AssertionError("the disconnect reached the machine's one credential store")

    monkeypatch.setattr(hostd_client, "fetch_json", _boom)
    answer = client.post("/api/v1/connect/google/disconnect?acknowledge=true", headers=auth)

    assert answer.status_code == 409, answer.text
    body = answer.json()
    assert body["error"] == "shared_boundary", body
    # It names the address, because "shared" is a claim the reader has to be able to check,
    # and it names the override, because a refusal with no way past it is a wall.
    assert hostd_client.DEFAULT_BASE_URL in body["hint"]
    assert "OPENASSIST_ALLOW_SHARED_BOUNDARY" in body["hint"]

    # AND THE OVERRIDE IS REAL, not a sentence. An operator who means it says so to the
    # process, and the call goes through to the boundary exactly as before.
    monkeypatch.setenv("OPENASSIST_ALLOW_SHARED_BOUNDARY", "1")
    monkeypatch.setattr(hostd_client, "fetch_json",
                        lambda *a, **k: {"slug": "google", "revoked_upstream": True})
    answer = client.post("/api/v1/connect/google/disconnect?acknowledge=true", headers=auth)
    assert answer.status_code == 200 and answer.json()["revoked_upstream"] is True


def test_the_client_asks_for_a_withdrawal_that_revokes_only_the_last_and_reads_what_one_would_do_by_a_get(monkeypatch):
    asked = []
    monkeypatch.setattr(hostd_client, "fetch_json", lambda path, **kw: asked.append((kw.get("method", "GET"), path)) or {})

    hostd_client.connector_disconnect("google", only_if_last=True)
    hostd_client.connector_withdrawal("google")
    hostd_client.connector_disconnect("google", acknowledge=True)

    assert asked == [("POST", "/v1/connect/google/disconnect?only_if_last=true"), ("GET", "/v1/connect/google/withdrawal"),
                     ("POST", "/v1/connect/google/disconnect?acknowledge=true")]
    assert "dry_run" not in inspect.signature(hostd_client.connector_disconnect).parameters, "a withdrawal has no dry-run mode"


def test_a_throwaway_instance_may_ask_what_a_withdrawal_would_do_and_may_not_do_it(monkeypatch):
    monkeypatch.delenv("OPENASSIST_HOST_ADAPTER_URL", raising=False)
    monkeypatch.delenv("OPENASSIST_HOSTD_URL", raising=False)
    monkeypatch.delenv("OPENASSIST_ALLOW_SHARED_BOUNDARY", raising=False)
    monkeypatch.setattr(hostd_client, "fetch_json", lambda path, **kw: {"slug": "google", "kept_for": []})

    with pytest.raises(hostd_client.HostdRefused) as refused:
        hostd_client.connector_disconnect("google", only_if_last=True)
    assert refused.value.status == 409
    assert hostd_client.connector_withdrawal("google") == {"slug": "google", "kept_for": []}


#: Every way of writing the address of the ONE hostd this machine runs.
ONE_DAEMON_SPELT_FOUR_WAYS = (
    "http://127.0.0.1:8787", "http://localhost:8787",
    "http://[::1]:8787", "http://host.docker.internal:8787",
)

#: Addresses that are somebody's deliberate choice rather than the inherited default: a
#: different port on this box, and a different machine entirely.
DELIBERATELY_ELSEWHERE = ("http://127.0.0.1:9999", "https://example.com:8787")


def test_every_spelling_of_this_machine_s_daemon_is_the_shared_one(monkeypatch):
    """Every spelling of one daemon must meet the refusal."""
    monkeypatch.setenv("OPENASSIST_ENV", "local")
    monkeypatch.delenv("OPENASSIST_ALLOW_SHARED_BOUNDARY", raising=False)
    for url in ONE_DAEMON_SPELT_FOUR_WAYS:
        monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", url)
        assert hostd_client.is_shared(), f"{url} addresses this box's own hostd"
        assert hostd_client.shared_boundary_refusal("disconnect") is not None, (
            f"{url} reaches the shared boundary and the destructive verb went through")
    for url in DELIBERATELY_ELSEWHERE:
        monkeypatch.setenv("OPENASSIST_HOST_ADAPTER_URL", url)
        assert not hostd_client.is_shared(), f"{url} was somebody's deliberate choice"


def test_the_status_carries_nothing_of_the_retired_sync(client, auth, connected):
    """The sync's state is gone from the card: no notes written, no stopped verdict, no backfill."""
    body = client.get("/api/v1/connect/status", headers=auth).json()
    assert set(body) == {"items", "setup", "hostd_reachable"}
    [google] = [item for item in body["items"] if item["slug"] == "google"]
    assert set(google) == {"slug", "name", "vendor", "manifest", "siblings", "live"}
    assert set(google["live"]) == {"known", "connected", "connected_ms", "scopes", "account", "client_configured"}


def test_the_card_is_told_what_else_a_disconnect_would_take_down(client, auth, monkeypatch, tmp_path):
    """One OAuth client per vendor, and Google revokes the grant rather than one token of it."""
    directory = google_consents(tmp_path, monkeypatch, "google-drive")
    shipped = json.loads((directory / "google.json").read_text(encoding="utf-8"))
    (directory / "elsewhere.json").write_text(json.dumps({**shipped, "name": "Elsewhere", "vendor": "Another"}), encoding="utf-8")

    items = {i["slug"]: i for i in client.get("/api/v1/connect/status", headers=auth).json()["items"]}

    assert [s["slug"] for s in items["google"]["siblings"]] == ["google-drive"]
    assert [s["name"] for s in items["google-drive"]["siblings"]] == ["Google Workspace"]
    assert items["elsewhere"]["siblings"] == [], "another vendor's consent does not share this client"
