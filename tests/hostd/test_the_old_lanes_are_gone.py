"""The hand-written wire and its routes are gone, and nothing still asks for them.

hostd's one road to a model is the forwarder (`/v1/anthropic/{path}`, `/v1/openai/{slug}/{path}`): the provider SDKs'
`base_url`s. A route that answers where this says it does not is a second road to a key. The box lane's routes are
gone the same way: the gateway's and the edge's box routes, which a Go source scan holds because no Python client can
reach them, and the vault's substitution route, which no process asks any more.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hostd import server

ROOT = Path(__file__).resolve().parents[2]
FULL = "full-token-not-a-real-secret"
GONE = [("post", "/v1/chat"), ("post", "/v1/chat/completions"), ("post", "/v1/embeddings"),
        ("get", "/v1/models?provider=openai"), ("post", "/v1/box/chat"), ("post", "/v1/run"),
        ("post", "/v1/edge/substitute")]
PATHS = ("/v1/chat", "/v1/embeddings", "/v1/models", "/v1/box/chat")


@pytest.mark.parametrize("method,path", GONE)
def test_a_route_that_was_deleted_answers_404_even_to_the_full_bearer(tmp_path, monkeypatch, method, path):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    client = TestClient(server.create_app(token=FULL), raise_server_exceptions=False)

    answer = client.request(method.upper(), path, headers={"Authorization": f"Bearer {FULL}"}, json={})

    assert answer.status_code == 404, (path, answer.status_code, answer.text)
    assert not {(m.upper(), p.partition("?")[0]) for m, p in GONE} & set(server.ROUTE_SCOPES)


@pytest.mark.parametrize("module", ["hostd.wire", "hostd.egress", "hostd.routes.chat", "hostd.routes.boxchat",
                                    "hostd.routes.embeddings", "hostd.routes.engine_model", "hostd.routes.boxsecrets"])
def test_the_modules_are_gone(module):
    assert importlib.util.find_spec(module) is None


def test_nothing_in_core_calls_a_route_hostd_no_longer_serves():
    """A call to a deleted route is a 404 at the moment somebody needs it. Read off the tree: every literal path
    handed to `fetch_json` under `core/`."""
    asked = []
    for path in sorted((ROOT / "core").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "fetch_json"
                    and node.args):
                head = node.args[0]
                text = head.value if isinstance(head, ast.Constant) else ast.unparse(head)
                asked.append((str(path.relative_to(ROOT)), text))
    assert asked, "the sweep found no fetch_json call at all, so it proves nothing"
    stale = [(f, t) for f, t in asked if any(p in t for p in PATHS)]
    assert not stale, stale


#: The box lane's routes in the gateway: the session box's exec, promotion and list, boxd's door, the capability a box
#: is claimed under, the edge's question about a box and its client of the vault's substitution route.
BOX_ROUTES = ("/v1/box/", "/boxes/", "/v1/port1024", "/v1/edge/box", "/v1/edge/substitute")
#: What the gateway's Go build no longer holds: the sentinel's two hops to the box daemon and the edge's box route.
BOX_PACKAGES = ("gateway/internal/boxclient", "gateway/internal/boxchat", "gateway/internal/edge")


def _go_sources():
    return sorted(p for p in (ROOT / "gateway").rglob("*.go") if not p.name.endswith("_test.go"))


def _box_routes_spelled(text):
    """The box routes a Go source spells: a quoted or backticked path, bare or after a method (Go 1.22's
    `"POST /v1/box/exec"`), with or without the trailing slash a prefix route carries."""
    literals = re.findall(r'["`](?:[A-Z]+ )?(/[^"`\s]*)["`]', text)
    return [lit for lit in literals if any(lit.startswith(route) or lit == route.rstrip("/") for route in BOX_ROUTES)]


def test_no_go_file_serves_a_box_route():
    """A path literal is the route: the mux spells every one it serves and the edge's client every one it asks."""
    spelled = []
    for path in _go_sources():
        spelled += [(str(path.relative_to(ROOT)), lit) for lit in _box_routes_spelled(path.read_text(encoding="utf-8"))]
    assert not spelled, spelled


@pytest.mark.parametrize("source", [
    'mux.HandleFunc("/v1/box/exec", h)', 'mux.HandleFunc("POST /v1/box/exec", h)', "mux.HandleFunc(`/v1/port1024/`, h)",
    'mux.HandleFunc("/boxes", h)', 'mux.HandleFunc("/v1/box", h)', 'const PathBox = "/v1/edge/box"',
    'post(ctx, c, "vault", "/v1/edge/substitute", w)'])
def test_the_scan_catches_each_way_a_box_route_comes_back(source):
    assert _box_routes_spelled(source), source


def test_the_scan_leaves_the_routes_that_stay():
    kept = 'mux.HandleFunc("/authorize", h); mux.HandleFunc("POST /v1/edge/redeem", h); x := "/v1/boxer"; "a/boxes/b"'
    assert _box_routes_spelled(kept) == []


def test_the_go_packages_of_the_box_lane_are_gone():
    assert _go_sources(), "the sweep found no Go source at all, so it proves nothing"
    assert [d for d in BOX_PACKAGES if (ROOT / d).exists()] == []
