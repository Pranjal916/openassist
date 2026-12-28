#!/usr/bin/env python3
"""Reads workspace-mcp's own scope map out of its source, so that the checked list's per-tool `scopes` are adopted from upstream and not typed.

    python3 tools/plugin_scopes.py <wheel or unpacked tree> [--services gmail calendar] [--sha256 <hex of the wheel>] > tests/plugins/tool_lists/workspace-mcp-2.2.1-scopes.json

Run at lock time, when `config/plugins/checked/` moves to another workspace-mcp. It reads the source as text (`ast`) and runs none of it: the
scopes of a tool are what its `@require_google_service(service, scopes)` decorator names (a group name resolved through `SCOPE_GROUPS`, a constant
of `auth/scopes.py`, or a list of those), the permission levels are `SERVICE_PERMISSION_LEVELS` of `auth/permissions.py`, and a service's tools are
the functions of its module that `main.py`'s `SERVICE_MODULES` names. A pattern it does not read (a decorator it has no rule for, a tool with none, a scope it cannot resolve)
is an error and never a guess. The answer is the file `tests/plugins/test_workspace_scopes.py` holds the checked entry to.

Standard library only, so the lock step needs no environment.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
import zipfile
from pathlib import Path

SERVICES = ("gmail", "calendar")


class Unreadable(ValueError):
    """The source is not in a shape this reads, and says where."""


def _tree(source: Path, member: str) -> ast.Module:
    if source.is_dir():
        text = (source / member).read_text(encoding="utf-8")
    else:
        with zipfile.ZipFile(source) as wheel:
            text = wheel.read(member).decode("utf-8")
    return ast.parse(text, filename=member)


def _assigned(tree: ast.Module, name: str) -> ast.expr:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name and node.value is not None:
            return node.value
    raise Unreadable(f"no module-level {name}")


def _constants(tree: ast.Module) -> dict[str, str]:
    """Every `NAME = "text"` of the module: the scope constants."""
    return {t.id: node.value.value for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str) for t in node.targets if isinstance(t, ast.Name)}


def _text(node: ast.expr, known: dict[str, str], where: str) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in known:
        return known[node.id]
    raise Unreadable(f"{where}: not a string or a scope constant")


def _strings(node: ast.expr, known: dict[str, str], where: str) -> list[str]:
    if not isinstance(node, (ast.List, ast.Tuple)):
        raise Unreadable(f"{where}: not a list")
    return [_text(item, known, where) for item in node.elts]


def groups(decorator_tree: ast.Module, consts: dict[str, str]) -> dict[str, str]:
    """`SCOPE_GROUPS` of `auth/service_decorator.py`: a short name to a scope."""
    node = _assigned(decorator_tree, "SCOPE_GROUPS")
    if not isinstance(node, ast.Dict):
        raise Unreadable("SCOPE_GROUPS: not a dict")
    return {_text(k, {}, "SCOPE_GROUPS key"): _text(v, consts, "SCOPE_GROUPS value") for k, v in zip(node.keys, node.values, strict=True) if k is not None}


def levels(permissions_tree: ast.Module, consts: dict[str, str]) -> dict[str, list[list]]:
    """`SERVICE_PERMISSION_LEVELS`: for each service, `[level, [the scopes that level adds]]` from the least permissive up."""
    node = _assigned(permissions_tree, "SERVICE_PERMISSION_LEVELS")
    if not isinstance(node, ast.Dict):
        raise Unreadable("SERVICE_PERMISSION_LEVELS: not a dict")
    out: dict[str, list[list]] = {}
    for key, value in zip(node.keys, node.values, strict=True):
        service = _text(key, {}, "SERVICE_PERMISSION_LEVELS key") if key is not None else ""
        if not isinstance(value, ast.List):
            raise Unreadable(f"{service}: not a list of levels")
        rows = []
        for item in value.elts:
            if not (isinstance(item, ast.Tuple) and len(item.elts) == 2):
                raise Unreadable(f"{service}: a level is (name, [scopes])")
            rows.append([_text(item.elts[0], {}, f"{service} level"), _strings(item.elts[1], consts, f"{service} level scopes")])
        out[service] = rows
    return out


def _scopes_of(decorator: ast.Call, consts: dict[str, str], by_group: dict[str, str], where: str) -> list[str]:
    if len(decorator.args) < 2:
        raise Unreadable(f"{where}: require_google_service without its scopes")
    arg = decorator.args[1]
    names = _strings(arg, consts, where) if isinstance(arg, (ast.List, ast.Tuple)) else [_text(arg, consts, where)]
    return [by_group.get(name, name) for name in names]


def _called(decorator: ast.Call) -> str:
    """The name a decorator call is made by, bare (`require_google_service(...)`) or as an attribute (`auth.require_google_service(...)`, `server.tool()`)."""
    func = decorator.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def tools(module_tree: ast.Module, consts: dict[str, str], by_group: dict[str, str], module: str,
          no_scope: frozenset[str] = frozenset()) -> dict[str, list[str]]:
    """The tools of one service's module with the scopes each needs: a function under `@server.tool(...)` is a tool of its own name, and one under
    `@require_google_service` names its scopes. A tool with another decorator for its service (`require_multiple_services`) is an error here, and so is a tool with none
    unless `no_scope` names it as one that truly needs no scope (`--no-scope`): a tool the reader cannot place is never recorded as needing nothing."""
    found: dict[str, list[str]] = {}
    for node in module_tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        calls = [d for d in node.decorator_list if isinstance(d, ast.Call)]
        named = {_called(d) for d in calls}
        if "tool" not in named:
            continue
        if "require_multiple_services" in named:
            raise Unreadable(f"{module}.{node.name}: require_multiple_services is not read; add a rule for it")
        needs = [d for d in calls if _called(d) == "require_google_service"]
        if len(needs) > 1:
            raise Unreadable(f"{module}.{node.name}: two require_google_service decorators")
        if not needs and node.name not in no_scope:
            raise Unreadable(f"{module}.{node.name}: a tool with no require_google_service; name it in --no-scope if it truly needs no scope")
        found[node.name] = _scopes_of(needs[0], consts, by_group, f"{module}.{node.name}") if needs else []
    return found


def read(source: Path, services: tuple[str, ...] = SERVICES, no_scope: frozenset[str] = frozenset()) -> dict:
    """`{levels, tools}` for `services` of the workspace-mcp at `source`, as the vector holds them. `no_scope` names the tools that truly need no scope."""
    consts = _constants(_tree(source, "auth/scopes.py"))
    by_group = groups(_tree(source, "auth/service_decorator.py"), consts)
    every = levels(_tree(source, "auth/permissions.py"), consts)
    modules = _assigned(_tree(source, "main.py"), "SERVICE_MODULES")
    if not isinstance(modules, ast.Dict):
        raise Unreadable("SERVICE_MODULES: not a dict")
    where = {_text(k, {}, "SERVICE_MODULES key"): _text(v, {}, "SERVICE_MODULES value") for k, v in zip(modules.keys, modules.values, strict=True) if k is not None}
    out: dict = {"levels": {}, "tools": {}}
    for service in services:
        if service not in where or service not in every:
            raise Unreadable(f"{service}: not a service of this workspace-mcp")
        member = where[service].replace(".", "/") + ".py"
        out["levels"][service] = every[service]
        out["tools"][service] = tools(_tree(source, member), consts, by_group, where[service], no_scope)
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("source", type=Path, help="a workspace-mcp wheel, or the tree it unpacks to")
    parser.add_argument("--services", nargs="+", default=list(SERVICES))
    parser.add_argument("--no-scope", nargs="*", default=[], metavar="TOOL", help="tools that truly need no scope (workspace-mcp's gmail and calendar modules have none)")
    parser.add_argument("--sha256", help="the sha256 the wheel must have: the lock's pin, checked before anything is read")
    args = parser.parse_args(argv)
    note = str(args.source.name)
    if args.source.is_file():
        digest = hashlib.sha256(args.source.read_bytes()).hexdigest()
        if args.sha256 and digest != args.sha256:
            print(f"{args.source} hashes to {digest}, not the pin {args.sha256}", file=sys.stderr)
            return 1
        note = f"{args.source.name} sha256 {digest}"
    try:
        found = read(args.source, tuple(args.services), frozenset(args.no_scope))
    except Unreadable as exc:
        print(f"unreadable: {exc}", file=sys.stderr)
        return 1
    json.dump({"from": f"workspace-mcp, {note}, read by tools/plugin_scopes.py (ast, nothing imported)", **found}, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
