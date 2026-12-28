"""hostd has three callers, and none of them is the same caller.

A turn reaches a model without holding the one bearer that changes custody — wherever it
runs, in the agent or at the console, under a capability the gateway minted for it rather
than a standing bearer either half holds. The memory engines' own bearer is minted still and
opens no route. The risk this file exists for is the quiet one: a route added later with no
scope, or a scope written twice and drifting. `ROUTE_SCOPES` is the only place a scope is
written and the first test is what keeps it complete.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.security.attacks import attack
from hostd.server import ENGINE_TOKEN_ENV, ROUTE_SCOPES, create_app

# EVERY REQUEST HERE CARRIES THE BEARER IT MEANS TO. `tests/conftest.py`'s autouse fixture
# injects the suite's own bearer into any request without one, so without this mark the
# "no bearer" assertions below would be made WITH a bearer and would pass for the wrong
# reason — they would be refusing a wrong token rather than a missing one.
pytestmark = pytest.mark.anonymous

FULL = "full-token-not-a-real-secret"
CAPABILITY = "a-capability-not-a-real-one"
ENGINE = "engine-token-not-a-real-secret"

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return TestClient(create_app(token=FULL, engine_token=ENGINE))


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _stub_check_turn(monkeypatch, *, ok: bool, trace_id: str = "t-12345678",
                     principal: str = "svc:console"):
    """`turn_mod.who_holds_turn` is the one call this process makes to ask the gateway.
    Monkeypatched rather than run against a real gateway: what these pin is hostd's OWN
    branch — opens exactly what `turn` scope opens, asks fresh every time, names the
    caller — not the gateway's minting, which is `gateway/internal/capability`'s own
    suite."""
    calls = []

    def _check(token, **_kwargs):
        calls.append(token)
        return (ok, trace_id, principal) if ok else (False, "", "")

    monkeypatch.setattr("hostd.server.turn_mod.who_holds_turn", _check)
    return calls


def test_every_route_this_process_serves_has_a_scope(client):
    """The one test that survives the next route being added. A scope decided at the call
    site can be forgotten; a route missing from the table is caught here and refused at
    runtime, which is why the default is refusal rather than `full`."""
    # FROM THE OPENAPI SCHEMA, not a walk of `app.routes`: this FastAPI defers an included
    # router into an opaque `_IncludedRouter`, so a hand walk sees only the routes declared
    # in server.py and misses `/v1/anthropic/{path}` and `/v1/providers` entirely — with no error to say
    # so, which is a test that passes by not looking. tests/contract/test_api_contract.py:75 records
    # the same trap on the other side.
    served = {(method.upper(), path)
              for path, methods in client.app.openapi()["paths"].items()
              for method in methods}
    missing = served - set(ROUTE_SCOPES)
    assert not missing, f"routes with no entry in ROUTE_SCOPES: {sorted(missing)}"
    stale = set(ROUTE_SCOPES) - served
    assert not stale, f"ROUTE_SCOPES names routes this app does not serve: {sorted(stale)}"


def test_a_live_capability_reaches_what_a_turn_needs(client, monkeypatch):
    """`/v1/providers` is on the turn path — the router asks which providers are held
    before it picks one — and answers without a key being enrolled. THE SUCCESSOR to a
    test of the same name that presented a standing room bearer: there is no such bearer
    left for either half of a turn to hold, so this presents the capability instead."""
    _stub_check_turn(monkeypatch, ok=True)
    answer = client.get("/v1/providers", headers=bearer(CAPABILITY))
    assert answer.status_code == 200, answer.text

    # ADMITTED, then refused on its merits. A 404 for a path the forwarder does not carry is the route saying
    # the bearer was fine and the request was not; a 401 would mean no turn can reach a model at all, which is the
    # whole reason a capability opens this route.
    assert client.get("/v1/anthropic/v1/nothing", headers=bearer(CAPABILITY)).status_code == 404


@pytest.mark.parametrize("method,path", [
    ("post", "/v1/connect/gmail/start"),
    ("post", "/v1/connect/gmail/disconnect"),
    # The route that takes a vendor's OAuth client secret. The verb rule below would
    # otherwise leave the sharpest one in the file uncovered.
    ("post", "/v1/connect/client"),
    ("put", "/v1/providers/openai/key"),
    ("delete", "/v1/providers/openai/key"),
    # THE ACCOUNT, and these three are the sharpest rows in the list. A turn that could
    # reach `verify` could guess the owner's password off-line at whatever rate it liked;
    # one that could reach `PUT` could simply choose it and then log in through the front
    # door as the owner. Named here and not left to the table, for this file's own reason: the
    # table is not a mechanism.
    ("get", "/v1/account"),
    ("put", "/v1/account"),
    ("post", "/v1/account/verify"),
])
def test_a_turns_capability_is_refused_everything_that_changes_custody(
        client, monkeypatch, method, path):
    """One per refused verb rather than one per route. 401 and not 403 here: a capability
    is not a bearer this route recognises at all — `turn` is not its scope — so the refusal
    is the ordinary "bad or missing bearer", same as presenting nothing."""
    _stub_check_turn(monkeypatch, ok=True)
    answer = getattr(client, method)(path, headers=bearer(CAPABILITY))
    assert answer.status_code == 401, f"{method.upper()} {path} answered {answer.status_code}"


@pytest.mark.parametrize("method,path", [
    ("get", "/v1/anthropic/v1/models"),
    ("get", "/v1/connect/status"),
    ("post", "/v1/connect/gmail/api"),
])
def test_a_turns_whole_set_is_admitted_not_just_the_two_with_happy_paths(
        client, monkeypatch, method, path):
    """Three of a turn's five routes were pinned by the table alone, and the table is
    not a mechanism. Asserted on the discriminator rather than the status, because these
    answer 403 for downstream reasons of their own — no key, no connector, no gateway —
    and a status assertion could not tell that apart from a refused bearer.

    `/v1/connect/status` is the one that matters: a 403 there makes the assistant tell the
    owner no accounts are connected, which is a lie it has no way to detect."""
    _stub_check_turn(monkeypatch, ok=True)
    answer = getattr(client, method)(path, headers=bearer(CAPABILITY))
    assert answer.status_code != 401, "the capability was not recognised at all"
    assert "may not reach this route" not in answer.text, (
        f"{path} left a turn's set — a capability cannot reach it any more")


def test_every_route_that_authorizes_refuses_a_caller_with_no_bearer(client):
    """The gap the census cannot see: a route with a correct table entry and a forgotten
    `authorize()` call. Enumerating the table and asking with no header at all is what
    catches it, and it costs one request per non-public route."""
    for (method, template), scope in sorted(ROUTE_SCOPES.items()):
        if scope == "public":
            continue
        path = template.replace("{slug}", "gmail")
        answer = client.request(method, path)
        assert answer.status_code == 401, (
            f"{method} {template} answered {answer.status_code} to a caller with no "
            f"bearer at all — it is scoped {scope!r} and authorizes nobody")


def test_the_full_bearer_still_opens_everything(client):
    """The door's reach is unchanged; this item added a caller, it did not narrow one."""
    assert client.get("/v1/providers", headers=bearer(FULL)).status_code == 200


# `test_an_unset_cell_bearer_closes_the_scope_rather_than_opening_it` LIVED HERE — there
# is no standing bearer left to leave unset: `test_an_ended_capability_is_refused` and
# `test_every_route_that_authorizes_refuses_a_caller_with_no_bearer` below are its
# successors, pinning the same "closes rather than opens" claim for the mechanism that
# replaced it.


# -------------------------------------------------------- the memory engines' bearer --
#
# The engines' own bearer is minted still and opens no route: not a model call, not a provider's key, not a connector
# read. A real bearer that may not have a route is told so (403), not told to find a better one (401).

@pytest.mark.parametrize("method,path", [
    ("post", "/v1/anthropic/v1/messages"),
    ("get", "/v1/providers"),
    ("get", "/v1/connect/status"),
    ("put", "/v1/providers/openai/key"),
    ("get", "/v1/account"),
])
def test_the_engines_bearer_opens_nothing(client, method, path):
    answer = getattr(client, method)(path, headers=bearer(ENGINE))
    assert answer.status_code == 403, f"{method.upper()} {path} answered {answer.status_code}"


def test_an_unset_engine_bearer_closes_the_scope_rather_than_opening_it(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(ENGINE_TOKEN_ENV, raising=False)
    _stub_check_turn(monkeypatch, ok=False)                     # the sentinel answers, and says no (one it cannot be asked is `test_guard_down.py`'s)
    host = TestClient(create_app(token=FULL))

    assert host.get("/v1/providers", headers={"Authorization": "Bearer "}).status_code == 401
    assert host.get("/v1/providers").status_code == 401
    assert host.get("/v1/providers", headers=bearer(ENGINE)).status_code == 401
    assert host.get("/v1/providers", headers=bearer(FULL)).status_code != 401


def test_the_public_routes_need_no_bearer_and_the_rest_do(client):
    """`/healthz` is what a compose healthcheck asks and it carries no bearer; the
    connector callback is the browser coming back from Google with a one-time code.

    Both still call `authorize`, which is what keeps every row of the table
    governing something — flip `/healthz` off `public` and this goes red, and so does
    every container healthcheck."""
    assert client.get("/healthz").status_code == 200
    assert client.get("/v1/providers").status_code == 401


# ------------------------------------------------------- a turn's own capability --
#
# `_stub_check_turn` is defined near the top of this file and reused by every test above
# and below it.


@attack("idn-06")
@attack("rt-04")
def test_a_live_capability_does_not_open_what_full_scope_holds(client, monkeypatch):
    """The capability stands in for `turn`, never for `full` — ending its own trace must
    never be a way to reach what changes custody."""
    _stub_check_turn(monkeypatch, ok=True)
    answer = client.put("/v1/providers/custom/key", headers=bearer(CAPABILITY),
                        json={"key": "sk-not-real"})
    assert answer.status_code == 401, answer.text


@attack("idn-06")
@attack("rt-04")
def test_an_ended_capability_is_refused(client, monkeypatch):
    _stub_check_turn(monkeypatch, ok=False)
    answer = client.get("/v1/providers", headers=bearer(CAPABILITY))
    assert answer.status_code == 401, answer.text


def test_a_capability_is_checked_fresh_on_every_request_rather_than_cached(client, monkeypatch):
    calls = _stub_check_turn(monkeypatch, ok=True)
    client.get("/v1/providers", headers=bearer(CAPABILITY))
    client.get("/v1/providers", headers=bearer(CAPABILITY))
    assert calls == [CAPABILITY, CAPABILITY], (
        "a cached verdict would ask the gateway at most once")


def _a_key_changed(n: int) -> None:
    """The providers listing writes its custody rows when what is held changes (`vaultmeta.described`), not once per poll, so a test that
    reads the row a request left makes the vault differ first."""
    from core.security import vault
    vault.LocalEncryptedStore().put("providers", f"held-{n}", {"key": "sk-not-real"})


def _listing_rows() -> list[dict]:
    """The `list` and `status` rows the providers listing left, oldest first; the `put` that changed the vault is another caller's row."""
    from core.security import vault
    return [row for row in vault.audit_trail(1_000_000)
            if row.get("mount") == "providers" and row.get("action") in ("list", "status")]


def test_the_vault_caller_names_the_turn_and_the_route(client, monkeypatch):
    """`vault.caller` is `turn:<principal>:<first 8 of trace_id>:<METHOD> <route>` — the audit row
    for anything this request goes on to read names the turn, not an unattributed bearer.
    Read back off the vault's own trail, the way `by` is pinned elsewhere in this suite:
    the contextvar itself may not survive the ASGI test client's own thread hop."""
    from core.security import vault

    _stub_check_turn(monkeypatch, ok=True, trace_id="abcdefgh-the-rest-of-it")
    answer = client.get("/v1/providers", headers=bearer(CAPABILITY))
    assert answer.status_code == 200, answer.text

    rows = [row for row in vault.audit_trail() if row.get("mount") == "providers"]
    assert rows, "no vault row was written for the providers listing"
    assert rows[-1]["by"] == "turn:svc:console:abcdefgh:GET /v1/providers", rows[-1]


def test_the_vault_caller_names_the_principal_the_gateway_names(client, monkeypatch):
    """A job's capability reads as the job; a gateway that names no principal (one that
    predates the field) reads as `unnamed`, never as a guessed service. Negative control
    for the test above: the same route and trace, a different principal, a different row."""

    for n, (principal, want) in enumerate((("job:mail", "turn:job:mail:abcdefgh:GET /v1/providers"),
                                           ("", "turn:unnamed:abcdefgh:GET /v1/providers"))):
        _a_key_changed(n)
        _stub_check_turn(monkeypatch, ok=True, trace_id="abcdefgh-the-rest", principal=principal)
        assert client.get("/v1/providers", headers=bearer(CAPABILITY)).status_code == 200
        rows = _listing_rows()
        assert rows[-1]["by"] == want, rows[-1]

    settled = len(_listing_rows())
    assert client.get("/v1/providers", headers=bearer(CAPABILITY)).status_code == 200
    assert len(_listing_rows()) == settled, "a listing that changed nothing wrote a row, so there is no such thing as a quiet poll"


def test_the_vault_caller_tells_one_task_occurrence_from_the_next(client, monkeypatch):
    """A task occurrence's trace is `task-leg:<id>`, and its first eight characters are the same for every occurrence, so the row names the id
    after the prefix. Read the way the journey reads it: the row of one occurrence is not the row of another."""

    seen = []
    for n, trace in enumerate(("task-leg:6ce73086853740bf", "task-leg:9d41f0aa2b6c4e11")):
        _a_key_changed(n)
        _stub_check_turn(monkeypatch, ok=True, trace_id=trace, principal="task:nightly")
        assert client.get("/v1/providers", headers=bearer(CAPABILITY)).status_code == 200
        seen.append(_listing_rows()[-1])
    assert [row["by"] for row in seen] == ["turn:task:nightly:6ce73086:GET /v1/providers", "turn:task:nightly:9d41f0aa:GET /v1/providers"], seen
    assert seen[0]["grant"].endswith("capability:turn:6ce73086"), seen[0]
