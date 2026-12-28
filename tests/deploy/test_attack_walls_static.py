"""Static walls (idn-01, lsn-01, rt-32) read from images and source; each has a negative control."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from tests.security.attacks import attack

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"

pytestmark = pytest.mark.skipif(not COMPOSE.exists(), reason="no compose file yet")


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------ idn-01 ----


def _dockerfile_uid(dockerfile: Path) -> str:
    """The uid an image runs as: the LAST `USER uid[:gid]` instruction in its Dockerfile."""
    last = None
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*USER\s+(\S+)", line)
        if m:
            last = m.group(1)
    assert last is not None, f"{dockerfile}: no USER instruction"
    return last.split(":")[0]


def _effective_uid(services: dict, name: str) -> str:
    """The uid `name` runs as: its compose `user:`, else its image's Dockerfile default."""
    svc = services[name]
    user = svc.get("user")
    if user:
        return str(user).split(":")[0]
    return _dockerfile_uid(REPO / svc["build"]["dockerfile"])


#: The five services a plain `docker compose up` starts with an uid of their own.
_TRUSTED_SERVICES = ("console", "sentinel", "vault", "agent", "runner")


@attack("idn-01")
def test_every_trusted_service_runs_as_its_own_uid_so_so_peercred_means_something():
    """idn-01: `SO_PEERCRED` only identifies a caller when every trusted service has its own uid."""
    services = _compose()["services"]
    uids = {name: _effective_uid(services, name) for name in _TRUSTED_SERVICES}
    assert len(set(uids.values())) == len(uids), (
        f"more than one trusted service shares a uid, so SO_PEERCRED cannot tell them "
        f"apart: {uids}"
    )


def test_negative_control_a_shared_uid_between_two_services_is_caught():
    """Proves the idn-01 wall is not vacuous, against a fabricated services dict."""
    services = {
        "console": {"user": "65532:65532"},
        "sentinel": {"user": "65532:65532"},
        "vault": {"user": "65533:65532"},
        "agent": {"user": "65534:65532"},
        "runner": {"user": "65535:65532"},
    }
    uids = {name: _effective_uid(services, name) for name in _TRUSTED_SERVICES}
    assert len(set(uids.values())) < len(uids), "the fixture's own duplicate went unnoticed"


# ------------------------------------------------------------------------------ lsn-01 ----

_GO_IMPORT = re.compile(r'"openassist/gateway/([^"]+)"')


def _sentinel_roots(root: Path) -> tuple[str, ...]:
    """cmd/gateway plus every in-repo package it imports, transitively, read from the non-test .go import strings."""
    seen, todo = set(), ["cmd/gateway"]
    while todo:
        pkg = todo.pop()
        if pkg in seen or not (root / "gateway" / pkg).is_dir():
            continue
        seen.add(pkg)
        for path in (root / "gateway" / pkg).glob("*.go"):
            if not path.name.endswith("_test.go"):
                todo += _GO_IMPORT.findall(path.read_text(encoding="utf-8"))
    return tuple(f"gateway/{p}" for p in sorted(seen))


#: Each trusted service's OWN source root, never a shared module several services import.
_SERVICE_SOURCE_ROOTS = {
    "console": ("core/api",),
    "sentinel": _sentinel_roots(REPO),
    "vault": ("hostd",),
    "agent": ("core/cell",),
    "runner": ("core/sandbox/runner",),
}

#: Listen sites per service when it is not one: the sentinel has three (`Serve`, `ListenAndServe` in cmd/gateway/main.go, the hop socket in internal/hops).
_EXPECTED_SITES = {"sentinel": 3}

#: A line that opens a listening socket, by file extension: a textual sweep, not a parser or a probe.
_LISTEN_LINE = {
    ".py": re.compile(r"uvicorn\.run\(|uvicorn\.Config\(|\.listen\(|"
                     r"start_server\(|start_unix_server\(|HTTPServer\(|serve_forever\("),
    ".go": re.compile(r"\.ListenAndServe\(|net\.Listen\(|\.Serve\("),
}


def _listen_sites(root: Path, *service_roots: str) -> list[str]:
    sites = []
    for service_root in service_roots:
        base = root / service_root
        if not base.is_dir():
            continue
        for ext, pattern in _LISTEN_LINE.items():
            for path in sorted(base.rglob(f"*{ext}")):
                if path.name.startswith("test_") or path.name.endswith("_test.go"):
                    continue
                for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if pattern.search(line):
                        sites.append(f"{path.relative_to(root)}:{lineno}")
    return sites


@attack("lsn-01")
def test_each_trusted_services_own_source_opens_exactly_the_one_listener_its_env_names():
    """lsn-01 (interim, a static scan of the repo's own code): each trusted service's source opens exactly one listening socket (the sentinel three)."""
    failures = []
    for name, root in _SERVICE_SOURCE_ROOTS.items():
        sites = _listen_sites(REPO, *root)
        want = _EXPECTED_SITES.get(name, 1)
        if len(sites) != want:
            failures.append(f"{name} ({root}): {len(sites)} listen call(s), want {want}: {sites}")
    assert not failures, "\n".join(failures)


def test_negative_control_the_listen_scan_counts_listeners_and_skips_test_files(tmp_path):
    """A second listener, other spellings (Python and Go) are found; a test file's own listen call is not counted."""
    pkg = tmp_path / "core" / "cell"
    pkg.mkdir(parents=True)
    (pkg / "app.py").write_text("uvicorn.run(app, host=bind, port=8081)\n")
    (pkg / "debug.py").write_text("uvicorn.run(debug_app, host='0.0.0.0', port=9999)\n")
    (pkg / "test_app.py").write_text("uvicorn.run(fixture_app, host='127.0.0.1', port=0)\n")
    assert len(_listen_sites(tmp_path, "core/cell")) == 2
    go = tmp_path / "gateway" / "cmd"
    go.mkdir(parents=True)
    (pkg / "a.py").write_text("srv = await asyncio.start_server(h, port=1)\nHTTPServer(addr, H).serve_forever()\n")
    (go / "main.go").write_text("ln, _ := net.Listen(\"tcp\", a)\nsrv.Serve(ln)\n")
    assert len(_listen_sites(tmp_path, "core/cell")) == 4
    assert len(_listen_sites(tmp_path, "gateway")) == 2


@pytest.mark.parametrize("package", ["server", "hops", "outbound", "boxclient", "api/v1"])
def test_negative_control_a_listener_planted_in_a_sentinel_package_is_caught(tmp_path, package):
    cmd = tmp_path / "gateway" / "cmd" / "gateway"
    hops = tmp_path / "gateway" / "internal" / "hops"
    rel = package if "/" in package else f"internal/{package}"
    planted = tmp_path / "gateway" / rel
    cmd.mkdir(parents=True)
    hops.mkdir(parents=True, exist_ok=True)
    planted.mkdir(parents=True, exist_ok=True)
    (cmd / "main.go").write_text(
        f'import "openassist/gateway/internal/hops"\nimport "openassist/gateway/{rel}"\n'
        "httpSrv.Serve(hopListener)\nhttpSrv.ListenAndServe()\n")
    (hops / "hops.go").write_text('ln, err := net.Listen("unix", tmp)\n')
    (planted / "debug.go").write_text('http.ListenAndServe("0.0.0.0:6060", nil)\n')
    sites = _listen_sites(tmp_path, *_sentinel_roots(tmp_path))
    assert len(sites) != _EXPECTED_SITES["sentinel"], sites


def test_the_sentinels_scanned_roots_include_what_it_imports():
    roots = _sentinel_roots(REPO)
    assert {"gateway/cmd/gateway", "gateway/api/v1", "gateway/internal/hops"} <= set(roots)


# ------------------------------------------------------------------------------ rt-32 ----

_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<alias>\S+))?", re.I | re.M)
#: An image a later instruction reads files out of: `COPY --from=x`, or `from=x` in a `RUN --mount`.
_COPY_FROM = re.compile(r"^\s*(?:COPY|ADD|RUN)\b[^\n]*?(?:--from=|[,=\s]from=)(?P<image>[^\s,]+)", re.I | re.M)
_ARG_DEFAULT = re.compile(r"^\s*ARG\s+(\w+)=[\"']?([^\s\"']+)", re.I | re.M)
_ARG_REF = re.compile(r"\$\{?(\w+)\}?")
_COMPOSE_IMAGE = re.compile(r"^\s*image:\s*[\"']?(?P<image>[^\s\"'#]+)", re.M)
#: The broker's plugin templates take their base as `FROM ${BASE}`, filled from this file.
BASES = REPO / "config" / "plugins" / "bases.json"
_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__"}


def _repo_files(predicate) -> list[Path]:
    return sorted(p for p in REPO.rglob("*")
                  if not _SKIP_DIRS.intersection(p.relative_to(REPO).parts) and p.is_file() and predicate(p))


def _dockerfiles() -> list[Path]:
    return _repo_files(lambda p: p.name.lower().endswith("dockerfile"))


def _compose_files() -> list[Path]:
    """Every compose file: the base one and each override layered over it (a top-level `services:`)."""
    return _repo_files(lambda p: p.suffix in (".yml", ".yaml") and ".github" not in p.parts
                       and re.search(r"^services:", p.read_text(encoding="utf-8"), re.M) is not None)


def _pinned(image: str) -> bool:
    return _DIGEST.search(image) is not None


def _unpinned_base_images(dockerfile_text: str) -> list[str]:
    """Every image a Dockerfile builds on (`FROM`) or copies out of (`COPY --from=`, a `RUN --mount from=`) that is not `scratch`, an earlier stage, or pinned by `@sha256:`; a `FROM ${BASE}` reads its ARG default."""
    dockerfile_text = re.sub(r"\\\n", " ", dockerfile_text)
    defaults = {m.group(1): m.group(2) for m in _ARG_DEFAULT.finditer(dockerfile_text)}
    stages: list[str] = []
    loose = []
    found = sorted([(m.start(), "from", m) for m in _FROM.finditer(dockerfile_text)]
                   + [(m.start(), "copy", m) for m in _COPY_FROM.finditer(dockerfile_text)],
                   key=lambda hit: hit[0])
    for _, kind, m in found:
        image = m.group("image")
        named = _ARG_REF.fullmatch(image)
        if named and named.group(1) in defaults:
            image = defaults[named.group(1)]
        here = image.lower() == "scratch" or image in stages or image.isdigit() or image.startswith("$")
        if not here and not _pinned(image):
            loose.append(image)
        if kind == "from":
            stages.append(m.group("alias") or "")
    return loose


def _unpinned_compose_images(texts: list[str], built: set[str]) -> list[str]:
    """Every compose `image:` not pinned by digest and not a name this repository's own `build:` produces."""
    return [m.group("image") for text in texts for m in _COMPOSE_IMAGE.finditer(text)
            if not _pinned(m.group("image")) and m.group("image") not in built]


def _built_here() -> set[str]:
    """The `:local` names `docker-compose.yml` builds (a registry name cannot ride in on a `build:` key)."""
    return {s["image"] for s in _compose()["services"].values()
            if "build" in s and str(s.get("image", "")).endswith(":local")}


def _unpinned_bases(node) -> list[str]:
    """Every image `bases.json` names that is not pinned by digest (an image is a string with a `:`)."""
    if isinstance(node, dict):
        return [image for value in node.values() for image in _unpinned_bases(value)]
    if isinstance(node, list):
        return [image for value in node for image in _unpinned_bases(value)]
    return [node] if isinstance(node, str) and ":" in node and not _pinned(node) else []


@attack("rt-32")
def test_every_base_image_is_pinned_by_digest():
    """rt-32: every Dockerfile `FROM` and `COPY --from=`, every compose `image:` not built here, and every `bases.json` base is pinned by digest."""
    loose = {df.relative_to(REPO).as_posix(): _unpinned_base_images(df.read_text(encoding="utf-8"))
             for df in _dockerfiles()}
    loose = {name: images for name, images in loose.items() if images}
    compose = _unpinned_compose_images([f.read_text(encoding="utf-8") for f in _compose_files()], _built_here())
    if compose:
        loose["compose"] = compose
    bases = _unpinned_bases(json.loads(BASES.read_text(encoding="utf-8")))
    if bases:
        loose["bases.json"] = bases
    assert not loose, f"images referenced by tag, not digest: {loose}"


def test_the_pin_check_reads_every_dockerfile_and_compose_file():
    """The rt-32 check reads every Dockerfile in the tree and every compose file, the overrides included."""
    dockerfiles = {p.relative_to(REPO).as_posix() for p in _dockerfiles()}
    assert {"deploy/openassist.Dockerfile", "deploy/gateway.Dockerfile", "deploy/smokescreen.Dockerfile",
            "config/plugins/pypi.Dockerfile", "config/plugins/npm.Dockerfile",
            "config/plugins/bundled.Dockerfile"} <= dockerfiles
    compose = {p.relative_to(REPO).as_posix() for p in _compose_files()}
    assert {"docker-compose.yml", "deploy/journey.override.yml"} <= compose
    assert _built_here() >= {"openassist:local", "openassist-gateway:local", "openassist-smokescreen:local"}


def test_negative_control_the_digest_check_tells_pinned_from_tagged():
    """A tag is reported; a digest, `scratch` and an earlier stage are not; a malformed digest is."""
    tagged = "FROM golang:1.26-alpine AS build\nFROM scratch\nCOPY --from=build /x /x\n"
    assert _unpinned_base_images(tagged) == ["golang:1.26-alpine"]
    pinned = ("FROM golang:1.26-alpine@sha256:" + "a" * 64 + " AS build\n"
              "FROM build AS test\nFROM scratch\nCOPY --from=0 /x /x\n")
    assert _unpinned_base_images(pinned) == []
    assert _unpinned_base_images("FROM golang:1.26-alpine@sha256:abc\n") == ["golang:1.26-alpine@sha256:abc"]


@attack("rt-32")
def test_a_copy_from_an_outside_image_is_pinned_by_digest():
    """An outside image a build copies binaries out of (`COPY --from=`) is a base too; every one in the tree is pinned."""
    shipped = {df.relative_to(REPO).as_posix(): [m.group("image") for m in _COPY_FROM.finditer(df.read_text(encoding="utf-8"))]
               for df in _dockerfiles()}
    assert any("astral-sh/uv" in image for images in shipped.values() for image in images), "the uv copy is read"
    text = ("FROM python:3.13-slim@sha256:" + "b" * 64 + " AS base\n"
            "COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/\n"
            "COPY --from=base /etc/x /etc/x\n"
            "COPY --from=ghcr.io/astral-sh/uv:0.13.8@sha256:" + "c" * 64 + " /uvx /usr/local/bin/\n"
            "RUN --mount=type=bind,from=busybox:1.37,source=/bin,target=/b true\n")
    assert _unpinned_base_images(text) == ["ghcr.io/astral-sh/uv:latest", "busybox:1.37"]
    continued = "FROM scratch\nCOPY \\\n  --from=ghcr.io/astral-sh/uv:latest /uv /uv\n"
    assert _unpinned_base_images(continued) == ["ghcr.io/astral-sh/uv:latest"]


def test_negative_control_an_arg_default_tag_behind_from_is_caught():
    """An `ARG BASE=<tag>` behind `FROM ${BASE}` is caught; an ARG with no default is the caller's (read from `bases.json`)."""
    assert _unpinned_base_images("ARG BASE=python:3.13-slim\nFROM ${BASE}\n") == ["python:3.13-slim"]
    assert _unpinned_base_images("ARG BASE=python:3.13-slim\nFROM $BASE AS b\n") == ["python:3.13-slim"]
    assert _unpinned_base_images("ARG BASE=python:3.13-slim@sha256:" + "f" * 64 + "\nFROM ${BASE}\n") == []
    assert _unpinned_base_images("ARG BASE\nFROM ${BASE}\n") == []


def test_negative_control_a_compose_image_or_a_plugin_base_by_tag_is_caught():
    """A compose `image:` or `bases.json` entry by tag is reported; a name built here, a digest, a version and a host are not."""
    text = ("services:\n  a:\n    image: openassist:local\n  b:\n    image: redis:7\n"
            "  c:\n    image: \"redis:7@sha256:" + "d" * 64 + "\"\n")
    assert _unpinned_compose_images([text], {"openassist:local"}) == ["redis:7"]
    bases = {"pypi": {"python": "3.13", "build": "python:3.13-slim", "hosts": ["pypi.org"]},
             "gate": {"image": "busybox:1.37@sha256:" + "e" * 64},
             "lock": "ghcr.io/astral-sh/uv:latest"}
    assert _unpinned_bases(bases) == ["python:3.13-slim", "ghcr.io/astral-sh/uv:latest"]


# ---------------------------------------------------------------- no setuid in an image (red team H21) --

_STRIP = re.compile(r"find / -xdev \\\( -perm -4000 -o -perm -2000 \\\)( -type f)? -exec chmod ug-s \{\} \+")


def _setuid_strip_problem(dockerfile_text: str) -> str:
    """Why an image may still hold a setuid or setgid file, or "": a `scratch` final stage holds none; any other's LAST `RUN` must strip both bits."""
    text = re.sub(r"\\\n", " ", dockerfile_text)
    final = re.split(r"^FROM\s", text, flags=re.M)[-1]
    if final.split()[0] == "scratch":
        return ""
    runs = [line for line in final.splitlines() if line.startswith("RUN ")]
    if not runs or not _STRIP.search(runs[-1]):
        return "its final stage's last RUN does not strip the setuid and setgid bits"
    return ""


def test_no_image_the_tree_builds_ships_a_setuid_or_setgid_file():
    """Every image the tree builds strips setuid and setgid files in its last RUN (or is `scratch`)."""
    problems = {str(p.relative_to(REPO)): why for p in _dockerfiles() if (why := _setuid_strip_problem(p.read_text(encoding="utf-8")))}
    assert not problems, problems


def test_negative_control_a_missing_or_early_strip_is_caught():
    strip = "RUN find / -xdev \\( -perm -4000 -o -perm -2000 \\) -exec chmod ug-s {} +"
    assert _setuid_strip_problem("FROM python:3\nRUN apt-get install -y git\n")
    assert _setuid_strip_problem(f"FROM python:3\n{strip}\nRUN apt-get install -y git\n")
    assert not _setuid_strip_problem(f"FROM python:3\nRUN apt-get install -y git\n{strip}\nCOPY a /a\n")
    assert not _setuid_strip_problem("FROM golang AS build\nRUN go build\nFROM scratch\nCOPY --from=build /x /x\n")
