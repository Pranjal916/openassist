"""`contracts/openapi.json` is what `tools/gen_openapi.py` makes from the door app, and holds what
it promises.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "tools" / "gen_openapi.py"
CONTRACT = ROOT / "contracts" / "openapi.json"

#: Shapes a credential takes: a provider or forge key prefix, a JWT, a PEM block, a bearer, or a long run of
#: mixed letters and digits.
SECRET_SHAPES = (
    re.compile(r"\b(sk|pk|rk)[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"\b(ghp|gho|ghs|ghu|github_pat|glpat|xox[abprs])[-_][A-Za-z0-9_-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*KEY-----"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?=[A-Za-z0-9+/_=-]*\d)(?=[A-Za-z0-9+/_=-]*[A-Za-z])[A-Za-z0-9+/_=-]{32,}"),
)


def _generator() -> Any:
    spec = importlib.util.spec_from_file_location("gen_openapi", GENERATOR)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _contract() -> dict[str, Any]:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def _operations(doc: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    methods = _generator().METHODS
    return [(method, path, op) for path, item in doc["paths"].items() for method, op in item.items() if method in methods]


def _examples_and_defaults(node: Any) -> list[Any]:
    found: list[Any] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("example", "examples", "default"):
                found.append(value)
            found.extend(_examples_and_defaults(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_examples_and_defaults(value))
    return found


def _openapi_path(path: str) -> str:
    """A Starlette `{name:converter}` is `{name}` in OpenAPI."""
    return re.sub(r"\{(\w+):\w+\}", r"{\1}", path)


def _secret_looking(value: Any) -> list[str]:
    text = value if isinstance(value, str) else json.dumps(value)
    return [shape.pattern for shape in SECRET_SHAPES if shape.search(text)]


def test_the_committed_contract_is_what_the_generator_makes():
    assert _generator().main(["--check"]) == 0, "contracts/openapi.json is stale: run `make openapi`"


def test_the_check_refuses_a_contract_that_drifted(tmp_path, monkeypatch):
    gen = _generator()
    stale = tmp_path / "openapi.json"
    stale.write_text(CONTRACT.read_text(encoding="utf-8").replace('"experimental"', '"stable"', 1), encoding="utf-8")
    monkeypatch.setattr(gen, "OUTPUT", stale)
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    assert gen.main(["--check"]) == 1


def test_no_courier_route_is_in_the_contract():
    from core.api import v1

    courier = {_openapi_path(route.path) for route in v1.courier.routes}
    assert courier, "control: the courier router has routes to look for"
    assert not courier & set(_contract()["paths"])


def test_every_kept_router_reaches_the_contract():
    from core.api import v1
    from core.api.v1 import openai_compat

    paths = set(_contract()["paths"])
    for router in (v1.public, v1.router, v1.guarded, openai_compat.guarded):
        assert {_openapi_path(r.path) for r in router.routes if getattr(r, "include_in_schema", True)} <= paths


def test_an_unknown_router_fails_the_generator():
    gen = _generator()
    with gen.door_app() as app:
        gen.partition(app)                                                 # control: the door as built passes
        stray = APIRouter(prefix="/api/v1")

        @stray.get("/stray")
        def stray_route() -> dict[str, str]:
            return {}

        app.include_router(stray)
        with pytest.raises(gen.UnknownRoute, match="neither kept nor dropped"):
            gen.schema(app)


def test_a_router_nested_inside_a_kept_one_fails_the_generator(monkeypatch):
    from core.api import v1

    gen = _generator()
    nested = APIRouter(prefix="/courier")

    @nested.post("/sneaky")
    def sneaky() -> dict[str, str]:
        return {}

    routes = list(v1.guarded.routes)
    v1.guarded.include_router(nested)
    try:
        with gen.door_app() as app, pytest.raises(gen.UnknownRoute, match="nested inside 'guarded'"):
            gen.partition(app)
    finally:
        v1.guarded.routes[:] = routes


def test_the_generator_touches_nothing_its_callers_environment_names(tmp_path, monkeypatch):
    """Building the door forgets a bridge token at the audit directory and at `OPENASSIST_BRIDGE_TOKEN_FILE`."""
    gen = _generator()
    audit, home, data = tmp_path / "audit", tmp_path / "home", tmp_path / "data"
    for d in (audit, home, data):
        d.mkdir()
    (audit / "bridge_token").write_text("live", encoding="utf-8")
    token = tmp_path / "elsewhere" / "token"
    token.parent.mkdir()
    token.write_text("live", encoding="utf-8")
    for name, value in {"OPENASSIST_AUDIT_DIR": audit, "OPENASSIST_BRIDGE_TOKEN_FILE": token,
                        "OPENASSIST_DATA_DIR": data, "HOME": home}.items():
        monkeypatch.setenv(name, str(value))
    (data / "bridge_token").write_text("live", encoding="utf-8")
    before = dict(__import__("os").environ)

    assert gen.main(["--check"]) == 0                                     # the child-process path
    with gen.door_app():                                                   # the in-process path
        pass

    assert (audit / "bridge_token").read_text(encoding="utf-8") == "live"
    assert token.read_text(encoding="utf-8") == "live"
    assert (data / "bridge_token").read_text(encoding="utf-8") == "live"
    assert sorted(p.name for p in tmp_path.rglob("*")) == sorted(
        ["audit", "bridge_token", "home", "data", "bridge_token", "elsewhere", "token"])
    assert dict(__import__("os").environ) == before


def test_an_app_level_route_outside_the_shell_fails_the_generator():
    gen = _generator()
    with gen.door_app() as app:
        @app.get("/api/v1/loose")
        def loose() -> dict[str, str]:
            return {}

        with pytest.raises(gen.UnknownRoute, match="outside every router"):
            gen.partition(app)


def test_every_operation_says_its_stability_and_the_stable_set_is_the_promise():
    from core.api.stability import STABLE

    ops = _operations(_contract())
    assert ops
    assert {op.get("x-stability") for _, _, op in ops} <= {"stable", "experimental"}
    assert all("x-stability" in op for _, _, op in ops)
    assert {(m.upper(), p) for m, p, op in ops if op["x-stability"] == "stable"} == STABLE


def test_a_stable_promise_with_no_route_fails_the_generator(monkeypatch):
    from core.api import stability

    gen = _generator()
    monkeypatch.setattr(stability, "STABLE", stability.STABLE | {("GET", "/api/v1/gone")})
    with gen.door_app() as app, pytest.raises(gen.UnknownRoute, match="does not serve"):
        gen.schema(app)


def test_the_version_is_the_constant_so_a_release_is_not_a_diff():
    assert _contract()["info"]["version"] == "v1"


def test_no_example_or_default_in_the_contract_looks_like_a_secret():
    flagged = {json.dumps(v): _secret_looking(v) for v in _examples_and_defaults(_contract()) if _secret_looking(v)}
    assert not flagged, f"a credential-shaped example or default would be published: {flagged}"


@pytest.mark.parametrize("planted", [
    "sk-proj-abcdefghijklmnop", "ghp_abcdefghijklmnopqrstuvwxyz", "AKIAABCDEFGHIJKLMNOP",
    "Bearer abcdefghijklmnop", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0",
    "-----BEGIN PRIVATE KEY-----", "3f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a",
])
def test_the_secret_scan_catches_a_planted_value(planted):
    doc = {"components": {"schemas": {"X": {"properties": {"k": {"default": planted}}}}}}
    assert any(_secret_looking(v) for v in _examples_and_defaults(doc))


@pytest.mark.parametrize("plain", ["UTC", "actionable", "", 0, 200, False, {}])
def test_the_secret_scan_passes_plain_defaults(plain):
    assert not _secret_looking(plain)


#: `(method, path, owner)` of a route allowed to hide from the schema, each with why. Empty: no route hides today.
HIDDEN_ALLOWED: dict[tuple[str, str, str], str] = {}


def _hidden_routes(app) -> set[tuple[str, str, str]]:
    """Every `include_in_schema=False` route the door serves, read from each included router's own routes."""
    from fastapi.routing import APIRoute

    names = {key: name for key, (name, _) in _generator().routers().items()}
    hidden = set()
    for route in app.routes:
        original = getattr(route, "original_router", None)
        owner, routes = (names.get(id(original), "?"), original.routes) if original is not None else ("door", [route])
        hidden |= {(method, r.path, owner) for r in routes if isinstance(r, APIRoute) and not r.include_in_schema
                   for method in sorted(r.methods or ())}
    return hidden


def test_no_route_hides_from_the_contract_unless_it_is_listed_with_a_reason():
    """The lockstep sees only schema-visible routes, so a door re-added with `include_in_schema=False` (a retired `/api/v1/tools/*` one, say) would serve unseen."""
    gen = _generator()
    with gen.door_app() as app:
        assert app.routes, "control: the door has routes"
        assert _hidden_routes(app) <= set(HIDDEN_ALLOWED)


def test_the_hidden_route_check_sees_a_hidden_route():
    gen = _generator()
    with gen.door_app() as app:
        stray = APIRouter(prefix="/api/v1")

        @stray.post("/tools/settings", include_in_schema=False)
        def stray_route() -> dict[str, str]:
            return {}

        app.include_router(stray)
        assert ("POST", "/api/v1/tools/settings", "?") in _hidden_routes(app)
