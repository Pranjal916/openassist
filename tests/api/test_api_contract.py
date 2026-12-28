"""A reflective contract suite over the FastAPI app."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrate_mod
from core.db.events import SqliteEventSink
from core.types import Caps, now_ms
from tests.doubles import fresh_db

TRACE_ID = "contract-trace-1"


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "contract-test-token")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return path


@pytest.fixture()
def client(db):
    """ANONYMOUS BY DESIGN, which has to be said out loud."""
    made = TestClient(create_app(db))
    made.headers["Authorization"] = ""
    return made


@pytest.fixture()
def auth():
    return {"Authorization": "Bearer contract-test-token"}


@pytest.fixture()
def seeded_client(db):
    """One real, finished run — so the legacy `/api/runs/{trace_id}` path has something to answer 200 for."""
    conn = migrate_mod.connect(db)
    sink = SqliteEventSink(conn)
    sink.start_run(TRACE_ID, "contract probe", "work", "cheap", "ollama", Caps(), now_ms())
    sink.finish_run(TRACE_ID, "ok", now_ms(), "done")
    conn.close()
    made = TestClient(create_app(db))
    made.headers["Authorization"] = ""      # anonymous, same reason as `client` above
    return made


# Introspected from `app.openapi()` rather than by walking `app.routes` directly.

@dataclass(frozen=True)
class Endpoint:
    method: str                    # "GET", "POST", ...
    path: str                      # the raw template, e.g. "/api/v1/sessions/{session_id}"
    path_params: dict[str, str]    # name -> OpenAPI type ("integer", "string", ...)


HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def _probe_app():
    # `create_app` never touches the path it is given until a request actually lands —
    # routers are mounted and static files are found on disk, but nothing opens the db —
    # so this is safe to build without a real database.
    return create_app(Path("/nonexistent/contract-probe.db"))


def _endpoints() -> list[Endpoint]:
    schema = _probe_app().openapi()
    out = []
    for path, methods in schema["paths"].items():
        for method, op in methods.items():
            if method.upper() not in HTTP_METHODS:
                continue
            params = {
                p["name"]: (p.get("schema") or {}).get("type", "string")
                for p in op.get("parameters", []) if p.get("in") == "path"
            }
            out.append(Endpoint(method.upper(), path, params))
    return out


_ENDPOINTS: list[Endpoint] = _endpoints()


def _fill_path(ep: Endpoint) -> str:
    """A concrete URL for `ep`, using a value that matches the schema's own declared type for each path param."""
    path = ep.path
    for name, kind in ep.path_params.items():
        value = "1" if kind in ("integer", "number") else "x"
        path = path.replace("{" + name + "}", value)
    return path


# Explicitly empty.
ALLOWLIST: frozenset[tuple[str, str]] = frozenset({
    # Signing in is the one mutating route that cannot require the credential, because producing one is what
    # it is for.
    ("POST", "/api/v1/login"),

    # TWO ROWS NOW, AND THE SECOND ONE IS A REAL LOSS OF COVERAGE — said plainly, because an allowlist that
    # reads like bookkeeping is how a boundary goes quiet.
    ("POST", "/api/v1/setup"),
    # `POST /api/v1/password` still requires a credential, so it answers 401 to the walk and PASSES it;
    # listing it would stop proving that.
})


def _mutating_targets() -> list[Endpoint]:
    out = []
    for ep in _ENDPOINTS:
        if ep.method not in {"POST", "PUT", "PATCH", "DELETE"}:
            continue
        if not (ep.path.startswith("/api/") or ep.path.startswith("/v1/")):
            continue
        if (ep.method, ep.path) in ALLOWLIST:
            continue
        out.append(ep)
    return out


_MUTATING_TARGETS = _mutating_targets()


@pytest.mark.parametrize(
    "ep", _MUTATING_TARGETS,
    ids=[f"{e.method}_{e.path}" for e in _MUTATING_TARGETS],
)
def test_every_mutating_route_requires_a_token(client, ep):
    """A write endpoint discovered by walking the route table, called with NO token."""
    path = _fill_path(ep)
    call = getattr(client, ep.method.lower())
    response = call(path, json={}) if ep.method != "DELETE" else call(path)
    assert response.status_code == 401, f'{ep.method} {path} returned {response.status_code} without a token, not 401'


def test_every_route_on_the_openai_face_needs_the_bearer(client):
    """The mechanical walk above covers writes; this face had a READ that did not."""
    for method, path in (("get", "/v1/models"), ("post", "/v1/chat/completions")):
        call = getattr(client, method)
        answered = call(path) if method == "get" else call(path, json={})
        assert answered.status_code == 401, (
            f"{method.upper()} {path} answered {answered.status_code} to a caller with no "
            f"credential: {answered.text[:200]!r}")


# Read paths kept alive from early on for the old, no-JavaScript dashboard (`core/api/door.py`).
LEGACY_API_PATHS: frozenset[str] = frozenset()   # emptied: the dashboard is gone

_API_STAR_PATHS = sorted({ep.path for ep in _ENDPOINTS if ep.path.startswith("/api/")})


@pytest.mark.parametrize("path", _API_STAR_PATHS, ids=_API_STAR_PATHS)
def test_route_paths_follow_the_grammar(path):
    """Every `/api/*` path is either versioned or pinned as a named legacy exception."""
    assert path.startswith("/api/v1/") or path in LEGACY_API_PATHS, (
        f"{path} is neither under /api/v1/ nor in the pinned LEGACY_API_PATHS set in "
        f"this file — it is a new, unversioned /api/* route."
    )


# The six server-rendered pages and the six unversioned JSON routes they linked to.
_PHASE_ONE_PATHS = ("/api/health", "/api/ledger", "/api/runs", f"/api/runs/{TRACE_ID}",
                    "/api/capabilities", "/api/schedule", "/api/proposals",
                    f"/run/{TRACE_ID}", "/schedule", "/proposals", "/proposals/1", "/briefing")


def test_the_root_sends_a_browser_to_mission_control(seeded_client):
    response = seeded_client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "/app"


@pytest.mark.parametrize("path", _PHASE_ONE_PATHS, ids=_PHASE_ONE_PATHS)
def test_the_phase_one_dashboard_answers_nobody(seeded_client, path):
    """404, not 200 and not 401: there is nothing there to guard."""
    response = seeded_client.get(path, follow_redirects=False)
    assert response.status_code == 404, f"{path} -> {response.status_code}: {response.text[:200]!r}"


@pytest.mark.parametrize(
    "method,path,body,expected_status",
    [
        ("get", "/api/v1/runs/nope", None, 404),
        ("get", "/api/v1/notes/999999", None, 404),
        ("post", "/api/v1/sessions", {}, 401),
        ("get", "/api/v1/spaces", None, 401),
        ("get", "/api/v1/audit?day=notadate", None, 400),
        # Non-finite floats reach a handler as real floats: `?days=nan` parsed, then `days <= 0` is False for
        # NaN and `int()` raised ValueError (OverflowError for inf) — a 500 on a malformed query instead of
        # the one-shape 400.
        ("get", "/api/v1/ledger?days=nan", None, 400),
        ("get", "/api/v1/ledger?days=inf", None, 400),
        # 422s were the FOURTH shape, and they escaped this rule for a whole phase because every case above
        # raises HTTPException and these do not.
        ("get", "/api/v1/runs?limit=9999", None, 422),
        ("get", "/api/v1/runs?limit=notanumber", None, 422),
        # And the FIFTH shape, which was the fourth's twin.
        ("get", "/api/v1/no-such-route", None, 404),
        ("get", "/api/v1/manual/../../CLAUDE.md", None, 404),
    ],
    ids=["runs-404", "notes-404", "sessions-401-no-token", "spaces-401-no-token", "audit-400-bad-day",
         "ledger-400-nan-days", "ledger-400-inf-days",
         "runs-422-out-of-range", "runs-422-wrong-type",
         "unmatched-route-404", "traversal-404"],
)
def test_errors_have_one_shape(client, auth, method, path, body, expected_status):
    """A single fix collapsed three error shapes into one: `{error, detail, hint?}`, always."""
    headers = {} if expected_status == 401 else auth
    call = getattr(client, method)
    response = (call(path, json=body, headers=headers) if body is not None
                else call(path, headers=headers))
    assert response.status_code == expected_status
    payload = response.json()
    assert isinstance(payload, dict), f"{path} body is not an object: {payload!r}"
    assert "error" in payload and "detail" in payload, f"{path} body missing a key: {payload!r}"
    assert isinstance(payload["error"], str)
    assert isinstance(payload["detail"], str)
    assert payload["detail"] != "", f"{path} has an empty detail"
    assert payload["detail"] != "None", f"{path} stringified a Python None into 'detail'"


def _empty_db_get_paths() -> list[str]:
    out = []
    for ep in _ENDPOINTS:
        if ep.method != "GET":
            continue
        if not ep.path.startswith("/api/v1"):
            continue
        if ep.path_params:
            continue
        # An infinite SSE stream. A TestClient GET on this would simply hang waiting
        # for the connection to close, which it never does on its own.
        if ep.path == "/api/v1/events/stream":
            continue
        # Asks the credentials process, not the database: on an empty database the answer is hostd's, and a
        # test rig has no hostd.
        if ep.path in ("/api/v1/account", "/api/v1/vault", "/api/v1/vault/audit", "/api/v1/approvals/grants",
                       "/api/v1/connect/callback", "/api/v1/plugins/resolve", "/api/v1/plugins/registry", "/api/v1/folders", "/api/v1/channels"):
            continue
        out.append(ep.path)
    return sorted(set(out))


_EMPTY_DB_GET_PATHS = _empty_db_get_paths()

#: A route whose answer is a file, not a JSON model: it is held to answering on an empty database above, and by its own tests for what it holds
#: (`tests/api/test_audit_export.py`), but `response.json()` is not how a client reads it.
_NOT_JSON = {"/api/v1/audit/export.csv"}
#: A route that asks the rooms broker, which this test does not run: "no room runs" and "nobody could say" are different answers, so it says 503.
_NEEDS_THE_BROKER = {"/api/v1/rooms"}


@pytest.mark.parametrize("path", _EMPTY_DB_GET_PATHS, ids=_EMPTY_DB_GET_PATHS)
def test_read_routes_answer_on_an_empty_database(client, auth, path):
    """Every parameter-free GET under /api/v1, hit against a freshly migrated database with zero rows anywhere."""
    response = client.get(path, headers=auth)
    assert response.status_code != 500, f"{path} 500'd against an empty database: {response.text[:500]!r}"
    if path in _NEEDS_THE_BROKER and response.status_code == 503:
        assert response.json()["error"] == "rooms_unreachable"
        return
    assert response.status_code in (200, 404), f'{path} returned {response.status_code}, neither 200 nor 404'
    if response.status_code == 404:
        payload = response.json()
        assert isinstance(payload, dict) and "error" in payload and "detail" in payload


@pytest.mark.parametrize("path", [p for p in _EMPTY_DB_GET_PATHS if p not in _NOT_JSON],
                         ids=[p for p in _EMPTY_DB_GET_PATHS if p not in _NOT_JSON])
def test_response_models_are_json_serialisable(client, auth, path):
    """The FastAPI handlers return plain dicts and dataclass-derived structures, not Pydantic response models."""
    response = client.get(path, headers=auth)
    payload = response.json()
    assert payload is not None or response.status_code == 404


def test_the_audit_says_which_of_its_traces_the_event_log_actually_has(db, auth, tmp_path,
                                                                       monkeypatch):
    """The dangling reference is the audit's finding, so the audit has to state it."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    from core.security.audit import audit_dir

    conn = migrate_mod.connect(db)
    sink = SqliteEventSink(conn)
    sink.start_run("audit-known-trace", "probe", "work", "cheap", "ollama", Caps(), now_ms())
    sink.finish_run("audit-known-trace", "ok", now_ms(), "done")
    conn.close()

    directory = audit_dir()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "gateway-2026-08-08.jsonl").write_text(
        '{"ts_ms": 1, "trace_id": "audit-known-trace", "tool": "Read", "decision": "allow"}\n'
        '{"ts_ms": 2, "trace_id": "trace-core-never-saw", "tool": "Bash", "decision": "deny"}\n'
        '{"ts_ms": 3, "tool": "Write", "decision": "deny"}\n',
        encoding="utf-8",
    )

    lines = TestClient(create_app(db)).get("/api/v1/audit", headers=auth).json()["lines"]
    by_tool = {line["tool"]: line for line in lines}

    assert by_tool["Read"]["known"] is True, "a trace core recorded must be openable"
    assert by_tool["Bash"]["known"] is False, (
        "a gateway decision against a trace the event log never received is the discrepancy "
        "this screen is for — it must not be offered as a working link")
    assert by_tool["Write"]["known"] is False, "no trace id at all cannot be known"


def test_the_endpoints_the_ui_depends_on_answer_on_an_empty_database(client, auth):
    """Every path the browser asks for on a first load, against a database with nothing in it."""
    # The first read of each of the five screens.
    first_load = ["/api/v1/sessions", "/api/v1/runs", "/api/v1/events", "/api/v1/ledger",
                  "/api/v1/schedule", "/api/v1/memory/notes", "/api/v1/settings",
                  "/api/v1/health"]
    for path in first_load:
        response = client.get(path, headers=auth)
        assert response.status_code == 200, f"{path} → {response.status_code}"
