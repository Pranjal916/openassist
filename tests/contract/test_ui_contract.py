"""The browser and the server, checked against each other."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from core.api import create_app
from tests.doubles import fresh_db

ROOT = Path(__file__).resolve().parents[2]
VIEWS = ROOT / "frontend" / "src" / "surfaces"
STATIC = ROOT / "core" / "ui" / "static"
LIB = ROOT / "frontend" / "src" / "kernel" / "lib"
# The views and `lib/` (the SSE subscription, the streaming POST), recursively, `.ts` and `.tsx`:
# a narrower glob silently stops checking endpoints.
VIEW_FILES = sorted(p for p in VIEWS.rglob("*") if p.suffix in (".ts", ".tsx"))
# `lib/` is checked for real routes too, but separately: `format.ts` and `useResource.ts`
# legitimately fetch nothing, so they are not folded into the view files above.
LIB_FILES = sorted(p for p in LIB.glob("*.ts*"))

# Four call shapes put a path on the wire:
#   api("/runs")                       a document
#   download("/export")                a POST whose answer is a file
#   stream(`/sessions/${id}/chat`, …)  a streaming POST
#   api(`/brains/${ns}/notes?limit=1`) a template literal
# The path is read to the end of the first argument; a run-time part is a `{}` hole, so
# `/runs/${id}/trace` is checked as `/runs/{}/trace`. Generics are `<[^()\n]*>`, not `<[^>]*>`,
# so a nested one (`api<RunPage<Run>>(...)`) is still seen.
_CALL = re.compile(r'\b(?:ctx\.)?(?:api|stream|download)\s*(?:<[^()\n]*>)?\(')
#: What the page works out at run time stands as this in a path, one segment or the end of one.
HOLE = "{}"


def _routes(app) -> set[str]:
    """Every path the app actually serves, prefixes resolved."""
    return set(app.openapi().get("paths", {}))


def _template(path: str) -> str:
    """Turn a called path into the route template it should match."""
    return "/api/v1" + path.split("?", 1)[0]


def _segment_fits(called: str, route: str) -> bool:
    """One segment of a call against one of a route's."""
    if HOLE + HOLE in called:
        return False
    if route.startswith("{"):
        return called != ""
    if called == route:
        return True
    if HOLE not in called:
        return False
    return re.fullmatch("[^/]*".join(map(re.escape, called.split(HOLE))), route) is not None


def _fits(called: str, route: str) -> bool:
    """Segment by segment, whole path to whole path."""
    want, have = called.split("/"), route.split("/")
    return len(want) == len(have) and all(map(_segment_fits, want, have))


def _matches(called: str, routes: set[str]) -> bool:
    """Does any real route accept this call? The query string is not part of a route."""
    template = _template(called)
    return any(_fits(template, route) for route in routes)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    path = tmp_path_factory.mktemp("contract") / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return create_app(path)


def _past_literal(text: str, at: int) -> int:
    """The index just past the string or template literal that opens at `text[at]`."""
    quote, i = text[at], at + 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == quote:
            return i + 1
        elif quote == "`" and text.startswith("${", i):
            i = _past_braces(text, i + 1)
        else:
            i += 1
    return i


def _past_braces(text: str, at: int) -> int:
    """The index just past the `}` that closes the `{` at `text[at]`."""
    depth, i = 0, at
    while i < len(text):
        if text[i] in "\"'`":
            i = _past_literal(text, i)
            continue
        depth += text[i] == "{"
        depth -= text[i] == "}"
        i += 1
        if depth == 0:
            break
    return i


def _terms(text: str, at: int) -> list[str]:
    """The `+`-joined terms of the first argument of the call whose `(` ends at `at`."""
    terms, start, depth, i = [], at, 0, at
    while i < len(text):
        c = text[i]
        if c in "\"'`":
            i = _past_literal(text, i)
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}" and depth == 0:
            break
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and c == ",":
            break
        elif depth == 0 and c == "+":
            terms.append(text[start:i])
            start = i + 1
        i += 1
    return [*terms, text[start:i]]


def _spelled(term: str) -> str:
    """What one term spells: a literal's own text with each `${...}` a hole, anything else a hole."""
    term = term.strip()
    if term[:1] not in ("\"", "'", "`") or _past_literal(term, 0) != len(term):
        return HOLE
    spelled, i = [], 1
    while i < len(term) - 1:
        if term[i] == "\\":
            spelled.append(term[i + 1])
            i += 2
        elif term[0] == "`" and term.startswith("${", i):
            spelled.append(HOLE)
            i = _past_braces(term, i + 1)
        else:
            spelled.append(term[i])
            i += 1
    return "".join(spelled)


def _called_paths(text: str) -> set[str]:
    """Every path the source puts on the wire, as the whole route it becomes, holes included."""
    spelled = ("".join(map(_spelled, _terms(text, m.end()))) for m in _CALL.finditer(text))
    return {path for path in spelled if path.startswith("/")}


def _unserved(text: str, routes: set[str]) -> list[str]:
    """The calls in `text` that no real route accepts."""
    return [called for called in sorted(_called_paths(text)) if not _matches(called, routes)]


@pytest.mark.parametrize("path", VIEW_FILES + LIB_FILES, ids=lambda p: p.stem)
def test_every_endpoint_a_view_calls_actually_exists(path: Path, app):
    """A view calling a route the server does not serve renders its failure state forever."""
    unserved = _unserved(path.read_text(), _routes(app))
    assert not unserved, "\n".join(
        f"{path.name} calls {called!r}, which resolves to {_template(called)!r} — no such route on the app"
        + (" (two variables run together can carry a slash: spell each form of the call out)"
           if HOLE + HOLE in called else "")
        for called in unserved)


#: What a call spells, as the whole route it becomes: a part the page works out at run time is `{}`.
SPELLED = [
    ("api(`/runs/${encodeURIComponent(traceId)}/trace`)", {"/runs/{}/trace"}),
    ('ctx.api("/proposals/" + id + "/decide", { method: "POST" })', {"/proposals/{}/decide"}),
    ('api<RunPage<Run>>("/runs?limit=60")', {"/runs?limit=60"}),
    ("api(`/vault/audit${query(filter)}`)", {"/vault/audit{}"}),
    ("api(`/a/${b(`${c}`)}/d`, { method: \"PUT\" })", {"/a/{}/d"}),
    ('api("/memory/claims", { method: "POST", body: { text, target: add } })', {"/memory/claims"}),
    ("api(`${base}/start`)", set()),
    ('api(cond ? "/a" : "/b")', set()),
]


@pytest.mark.parametrize(("source", "spelled"), SPELLED)
def test_a_call_is_read_to_the_end_of_its_path(source, spelled):
    assert _called_paths(source) == spelled


#: Each is a prefix the app serves, with a tail it does not.
MADE_UP = [
    "api(`/runs/${id}/frobnicate`)",
    'api("/runs/" + id + "/frobnicate")',
    'api<Claim>(`/memory/claims/${encodeURIComponent(c.id)}/frobnicate`, { method: "POST" })',
    "api(`/memory/areas/${name}/frobnicate`)",
]
#: Each is a route the app serves, spelled the way the views spell routes.
SERVED = [
    "api(`/runs/${encodeURIComponent(id)}/trace`)",
    'api("/memory/claims/" + id + "/pin", { method: "POST" })',
    "api<Record<string, Row[]>>(`/memory/${WHERE[kind]}`)",
    "api(`/memory/notes/${path}`)",
]


@pytest.mark.parametrize("source", MADE_UP)
def test_a_made_up_route_under_a_real_prefix_is_refused(source, app):
    """The head of each call is served, so a check that reads only the head passes all of them."""
    assert _called_paths(source), "the reader found no call to refuse"
    assert _unserved(source, _routes(app)) == sorted(_called_paths(source))


#: Two variables run together, and a segment with nothing in it where a route has a parameter.
UNREADABLE = [
    'api(`/memory/claims/${id}${verb === "edit" ? "" : `/${verb}`}`)',
    'api("/memory/claims/" + id + suffix)',
    'api("/runs/")',
    "api(`/runs//trace`)",
]


@pytest.mark.parametrize("source", UNREADABLE)
def test_a_call_the_check_cannot_read_whole_is_refused(source, app):
    assert _called_paths(source), "the reader found no call to refuse"
    assert _unserved(source, _routes(app)) == sorted(_called_paths(source))


def test_every_claim_verb_the_page_can_send_is_a_served_route(app):
    """The page spells the verb as a variable (`/memory/claims/${id}/${verb}`), which no reading of the call can check, so the vocabulary is checked here."""
    wire = (ROOT / "frontend" / "src" / "contract" / "wire.ts").read_text(encoding="utf-8")
    [listed] = re.findall(r"CLAIM_VERBS = \[([^\]]+)\] as const", wire)
    verbs = re.findall(r'"([a-z]+)"', listed)
    assert "edit" in verbs and len(verbs) > 1, f"read {verbs!r} out of CLAIM_VERBS"
    paths = app.openapi()["paths"]
    for verb in verbs:
        path, method = (("/api/v1/memory/claims/{claim_id}", "patch") if verb == "edit"
                        else (f"/api/v1/memory/claims/{{claim_id}}/{verb}", "post"))
        assert method in paths.get(path, {}), f"CLAIM_VERBS names {verb!r}: no {method.upper()} {path}"


@pytest.mark.parametrize("source", SERVED)
def test_a_served_route_spelled_with_a_variable_is_accepted(source, app):
    assert _called_paths(source)
    assert _unserved(source, _routes(app)) == []


def test_the_api_client_only_reaches_real_routes(app):
    """Same rule for `lib/`, which owns the three ways a request leaves this surface."""
    routes = _routes(app)
    for name in ("api.ts", "stream.tsx"):
        text = (LIB / name).read_text()
        for called in sorted(_called_paths(text)):
            assert _matches(called, routes), (
                f"lib/{name} calls {called!r}, which does not exist")
    assert "/api/v1/events/stream" in routes


#: The tree holds about ninety-five today; this is a floor, not a count, so adding a call never
#: touches it and a regex that stopped matching most of them fails.
CALLS_FLOOR = 50


def test_the_walk_is_looking_at_something(app):
    """The checks above are parametrised over the files this reads, and a rename of `surfaces/` would leave them an empty set that reads exactly like a clean run."""
    assert VIEW_FILES and LIB_FILES, "no frontend sources found: every check above walks nothing"
    found = sum(len(_called_paths(p.read_text())) for p in VIEW_FILES + LIB_FILES)
    assert found >= CALLS_FLOOR, (
        f"only {found} route literals were read out of the views and lib: the call regex is "
        f"stale and every check above is passing over most of what the UI asks the server")


def test_no_frame_the_browser_switches_on_was_invented_by_the_browser():
    """The half of the frame contract that belongs here: client ⊆ server."""
    from core.views.surfaces.live import FRAME_NAMES

    text = (LIB / "stream.tsx").read_text()
    switched = set(re.findall(r'event === "([a-z_]+)"', text))
    assert switched, "stream.tsx switches on no frame names at all — the regex is stale"
    unknown = switched - set(FRAME_NAMES)
    assert not unknown, (
        f"kernel/lib/stream.tsx handles {sorted(unknown)}, which core.views.surfaces.live.FRAME_NAMES does not "
        f"send. That branch can never run — somebody renamed a frame on one side.")


