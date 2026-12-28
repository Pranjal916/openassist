"""Write `contracts/openapi.json` from the door app: the HTTP API as a committed, reviewed contract.

    uv run python tools/gen_openapi.py           # rewrite the file (`make openapi`)
    uv run python tools/gen_openapi.py --check   # exit 1 when the file is not what the app makes

NEVER SERVED: the runtime keeps `openapi_url=None` (`core/api/door.py`); this file is for readers and a drift
test (`tests/contract/test_openapi_lockstep.py`), not for anyone who reaches the port.

FILTERED BY OWNING ROUTER, not by `include_in_schema` or a path prefix: the suite reads `app.openapi()` as its
route census, courier routes included, so hiding a route at its source would blind those tests. `KEEP` and
`DROP` name every router the door includes; a router in neither, or an app-level route outside `DOOR_SHELL`,
fails the run, so a new surface is classified in this file before it can reach the contract. The routers are
told apart by `_IncludedRouter.original_router`, FastAPI's own record of what `include_router` was given;
`uv.lock` pins FastAPI, and a bump that changes that shape fails here loudly rather than passing everything.

ISOLATED: building the door app has side effects on paths the environment names (it forgets a leftover bridge
token at `$OPENASSIST_AUDIT_DIR` and `$OPENASSIST_BRIDGE_TOKEN_FILE`), so `generate` builds it in a child
process whose environment holds no `OPENASSIST_*` variable of the caller's: HOME, the data directory and the
audit directory all point into one temp directory, and no bytecode is written. `door_app`, for in-process
tests, isolates the same variables and puts the caller's back after. A router nested inside a known one fails
the run: classification is by the router `include_router` was given at the door, so a nested one is named
there or not at all.

DETERMINISTIC: sorted keys at every level, and `info.version` is the constant `VERSION`, so a release is not a
diff. Each operation carries `x-stability` from `core/api/stability.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / "contracts" / "openapi.json"
VERSION = "v1"
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")

#: Routers whose routes are the contract, by the name `core.api.v1` (or `openai_compat`) gives them.
KEEP = ("public", "router", "guarded", "openai_compat.guarded")
#: Routers the door includes that are not the contract: `courier` is the room's, on a turn capability.
DROP = ("courier",)
#: The door's own routes, outside every router: the HTML shell and its redirects, not the API.
DOOR_SHELL = frozenset({("GET", "/"), ("GET", "/app"), ("GET", "/setup"), ("GET", "/app/{path:path}")})


class UnknownRoute(RuntimeError):
    """A router or app-level route this generator has not been told to keep or drop."""


def routers() -> dict[int, tuple[str, bool]]:
    """`id(router) -> (name, kept)` for every router the generator knows."""
    from core.api import v1
    from core.api.v1 import openai_compat

    named = {"public": v1.public, "router": v1.router, "guarded": v1.guarded, "courier": v1.courier,
             "openai_compat.guarded": openai_compat.guarded}
    assert set(named) == set(KEEP) | set(DROP)
    return {id(r): (name, name in KEEP) for name, r in named.items()}


def partition(app: Any) -> tuple[list[Any], dict[str, int]]:
    """The app's routes the contract keeps, and how many schema-visible routes each owner had.

    Raises `UnknownRoute` for a router or app-level route nobody classified."""
    from fastapi.routing import APIRoute

    known = routers()
    kept: list[Any] = []
    counts: dict[str, int] = {}
    for route in app.routes:
        original = getattr(route, "original_router", None)
        if original is not None:
            if id(original) not in known:
                raise UnknownRoute(f"a router included at {getattr(original, 'prefix', '?')!r} is neither "
                                   f"kept nor dropped: name it in KEEP or DROP in tools/gen_openapi.py")
            nested = [getattr(r.original_router, "prefix", "?") for r in original.routes
                      if getattr(r, "original_router", None) is not None]
            if nested:
                raise UnknownRoute(f"a router is nested inside {known[id(original)][0]!r} at {nested}: include it "
                                   f"on the door and name it in KEEP or DROP in tools/gen_openapi.py")
            name, keep = known[id(original)]
            counts[name] = counts.get(name, 0) + sum(
                len(r.methods or ()) for r in original.routes if isinstance(r, APIRoute) and r.include_in_schema)
            if keep:
                kept.append(route)
            continue
        if isinstance(route, APIRoute):
            if not route.include_in_schema:
                continue
            for method in sorted(route.methods or ()):
                if (method, route.path) not in DOOR_SHELL:
                    raise UnknownRoute(f"{method} {route.path} is an app-level route outside every router and "
                                       f"not the door's shell: put it on a router, or name it in DOOR_SHELL")
            counts["door"] = counts.get("door", 0) + len(route.methods or ())
    return kept, counts


def schema(app: Any) -> dict[str, Any]:
    """`app.openapi()`'s own generator over the kept routes, `info.version` fixed, every operation stamped."""
    from fastapi.openapi.utils import get_openapi

    from core.api.stability import STABLE, stability

    kept, _ = partition(app)
    doc = get_openapi(title=app.title, version=VERSION, openapi_version=app.openapi_version,
                      summary=app.summary, description=app.description, routes=kept,
                      separate_input_output_schemas=app.separate_input_output_schemas)
    served: set[tuple[str, str]] = set()
    for path, item in doc.get("paths", {}).items():
        for method in METHODS:
            if method in item:
                item[method]["x-stability"] = stability(method, path)
                served.add((method.upper(), path))
    missing = sorted(STABLE - served)
    if missing:
        raise UnknownRoute(f"core/api/stability.py promises operations the API does not serve: {missing}")
    return doc


def isolated_env(tmp: Path, base: dict[str, str]) -> dict[str, str]:
    """`base` with every `OPENASSIST_*` variable removed and HOME, the data and audit directories inside `tmp`."""
    env = {k: v for k, v in base.items() if not k.startswith("OPENASSIST_")}
    env.update(HOME=str(tmp / "home"), OPENASSIST_DATA_DIR=str(tmp / "data"),
               OPENASSIST_AUDIT_DIR=str(tmp / "audit"), PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    env.pop("PYTHONPYCACHEPREFIX", None)
    for name in ("home", "data", "audit"):
        (tmp / name).mkdir(exist_ok=True)
    return env


@contextmanager
def door_app() -> Iterator[Any]:
    """The door app built in this process on a throwaway environment (`isolated_env`); the caller's
    environment is put back after. For tests that change the app; `generate` uses a child process."""
    with tempfile.TemporaryDirectory(prefix="openassist-openapi-") as tmp:
        before = dict(os.environ)
        env = isolated_env(Path(tmp), before)
        os.environ.clear()
        os.environ.update(env)
        try:
            from core.api.door import create_app

            yield create_app(Path(tmp) / "data" / "openassist.db")
        finally:
            os.environ.clear()
            os.environ.update(before)


def render(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def generate() -> str:
    """The contract, built in a child process on `isolated_env` and read back from a file in its temp dir."""
    with tempfile.TemporaryDirectory(prefix="openassist-openapi-") as tmp:
        out = Path(tmp) / "openapi.json"
        done = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--emit", str(out)],
                              cwd=tmp, env=isolated_env(Path(tmp), dict(os.environ)),
                              capture_output=True, text=True, check=False)
        if done.returncode != 0:
            raise UnknownRoute(f"the generator's child process failed:\n{done.stdout}{done.stderr}")
        return out.read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when the committed file differs")
    parser.add_argument("--emit", type=Path, help=argparse.SUPPRESS)  # the child: build here, write there
    args = parser.parse_args(argv)
    if args.emit:
        from core.api.door import create_app

        args.emit.write_text(render(schema(create_app(Path(os.environ["OPENASSIST_DATA_DIR"]) / "openassist.db"))),
                             encoding="utf-8")
        return 0
    text = generate()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != text:
            print(f"{OUTPUT.relative_to(ROOT)} is stale: run `make openapi`", file=sys.stderr)
            return 1
        return 0
    OUTPUT.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
