"""A static scan, not the gate: every route a module under `core/` calls on the sentinel is on
`services.sentinel.console` in `config/policy.json`.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "config" / "policy.json"
MUX = ROOT / "gateway" / "internal" / "server" / "server.go"
CORE = ROOT / "core"

#: The one function the sentinel's grant check is: an exact route, or a route ending in "/" that
#: prefixes the path (`gateway/internal/policy/services.go` `ServiceGrants.Allows`).
def _allows(routes: list[str], path: str) -> bool:
    return any(path == r or (r.endswith("/") and path.startswith(r)) for r in routes)


def _console_routes(policy: dict | None = None) -> list[str]:
    policy = policy if policy is not None else json.loads(POLICY.read_text())
    return policy["services"]["sentinel"]["console"]


def _mux_routes() -> set[str]:
    """What the gateway serves for its callers: every `mux.HandleFunc("<path>"` in `routes()`."""
    return set(re.findall(r'mux\.HandleFunc\("(/[^"]*)"', MUX.read_text()))


def _is_gateway_url_call(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call)
            and (getattr(node.func, "id", None) == "gateway_url"
                 or getattr(node.func, "attr", None) == "gateway_url"))


def _path_literals(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name in {"_post", "_call"}:
                for arg in [*node.args, *(k.value for k in node.keywords)]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("/"):
                        found.add(arg.value)
        elif isinstance(node, ast.JoinedStr):
            parts = node.values
            for here, nxt in zip(parts, parts[1:]):
                if (isinstance(here, ast.FormattedValue) and _is_gateway_url_call(here.value)
                        and isinstance(nxt, ast.Constant) and str(nxt.value).startswith("/")):
                    found.add(str(nxt.value).split("?")[0])
    return found


def console_calls() -> dict[str, set[str]]:
    """{route: the modules under core/ that call it}."""
    calls: dict[str, set[str]] = {}
    for path in sorted(CORE.rglob("*.py")):
        text = path.read_text()
        if "gateway_url" not in text and "gateway_client" not in text:
            continue
        for route in _path_literals(ast.parse(text)):
            calls.setdefault(route, set()).add(str(path.relative_to(ROOT)))
    return calls


def test_the_scan_sees_the_calls_it_exists_to_guard():
    """A scan that finds nothing would pass every other test here."""
    calls = console_calls()
    for route in ("/authorize", "/execute", "/exec/outcome", "/redeem", "/reload", "/grants",
                  "/grants/revoke", "/grants/release", "/posture/inherit", "/posture/read", "/turns/begin",
                  "/turns/end", "/turns/check", "/turns/child", "/turns/answer"):
        assert route in calls, f"the scan no longer finds a call to {route}"
    assert "core/security/gateway_client.py" in calls["/posture/inherit"]
    assert "core/security/gateway_client.py" in calls["/posture/read"]


def test_every_route_the_console_calls_is_one_the_gateway_serves():
    unknown = sorted(set(console_calls()) - _mux_routes())
    assert not unknown, (
        f"core/ calls {unknown} on the sentinel, and gateway/internal/server/server.go serves no such route")


def test_the_console_list_in_the_shipped_policy_names_every_route_the_scan_finds_in_core():
    console = _console_routes()
    refused = {route: sorted(who) for route, who in console_calls().items() if not _allows(console, route)}
    assert not refused, (
        "the sentinel would answer these console calls with deny/service-not-granted; add each to "
        f"services.sentinel.console in config/policy.json: {refused}")


def test_a_route_missing_from_the_console_list_is_caught():
    """The negative control: the list as it shipped before the fork fix fails this same comparison."""
    policy = json.loads(POLICY.read_text())
    policy["services"]["sentinel"]["console"] = [r for r in _console_routes(policy) if r != "/posture/inherit"]
    console = _console_routes(policy)
    refused = [route for route in console_calls() if not _allows(console, route)]
    assert refused == ["/posture/inherit"]
