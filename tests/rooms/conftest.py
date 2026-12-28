"""A broker over a fake docker client, a fake vault and a real sqlite file, with a clock the test moves."""

from __future__ import annotations

import io
import itertools
import json
import tarfile
import threading
from pathlib import Path

import pytest

from core.rooms.adapters.engine import DockerEngine
from core.rooms.adapters.journal import SqliteJournal
from core.rooms.app.broker import Broker
from core.rooms.app.fetch import Packages
from core.rooms.app.images import Images
from core.rooms.domain.image import Bases, GateBase, NpmBase, PypiBase
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, parse
from core.rooms.ports import Handover, SecretsUnavailable
from core.tools import outputfilter
from tests.bridge.conftest import start_bridge  # noqa: F401  (the real bridge's rig: the walls that need a process per room)
from core.rooms.domain.image import reference
from tests.rooms.fakes import KEY, FakeBridge, FakeDocker, FakePlugins
from tests.rooms.tickets import SIGNER

OTHER_KEY = "ac" * 32


def acl_of(fake_docker) -> list[str]:
    """The hosts the room's proxy was given to allow."""
    proxy = next(b for b in fake_docker.created if b.name.endswith("-proxy"))
    with tarfile.open(fileobj=io.BytesIO(proxy.archive)) as tar:
        return json.loads(tar.extractfile("etc/smokescreen/acl.yaml").read())["default"]["allowed_domains"]


def eventually(check, seconds: float = 3.0) -> bool:
    waited = threading.Event()
    for _ in range(int(seconds / 0.01)):
        if check():
            return True
        waited.wait(0.01)
    return False


def binds(box):
    """The folders of the room, and not the secrets' tmpfs volume."""
    return [(m["Source"], m["Target"], m["ReadOnly"]) for m in box.kwargs["mounts"] if m["Type"] == "bind"]


@pytest.fixture
def stderr_so_far(capsys):
    """A reader of everything written to stderr since the test began."""
    seen: list[str] = []

    def read() -> str:
        seen.append(capsys.readouterr().err)
        return "".join(seen)
    return read
#: What the plugin store names for `PLUGIN` and for `OTHER`: the broker holds them under the tag it gave them.
IMAGE, OTHER_IMAGE = reference(KEY), reference(OTHER_KEY)
PLUGIN, OTHER = "time", "other"
OWNER = "broker-a"
WORKSPACE = "/data/workspace"
DECLARED = "/srv/declared"
ELSEWHERE = "/srv/other"
GMAIL_ROOT = "/srv/gmail"
DIGEST = "ab" * 32
TICKET, TRACE = "the-sentinels-ticket", "turn-1"
TOOLS = ("get_current_time", "convert_time")
VALUES = {"a": "fixture-value-of-a-not-real", "b": "fixture-value-of-b-not-real"}


def derived(**change) -> dict:
    """The room core derived for `PLUGIN`, as it reaches the broker: no image, and `spec_digest` the digest of the rest."""
    raw = {"command": ["true"], "plugin": PLUGIN, "workload": DIGEST, "spec_digest": DIGEST, **change}
    return {**raw, "spec_digest": parse(raw).digest()}


def start(broker: Broker, ticket: str = TICKET, trace: str = TRACE, **change) -> str:
    return broker.start(derived(**change), ticket, trace)


class FakeVault:
    """Answers what hostd's route would: the values of exactly the names asked and the tools of the spec, or a refusal."""

    def __init__(self) -> None:
        self.asked: list[tuple] = []
        self.refuse = self.fail = ""
        self.values = dict(VALUES)
        self.tools = TOOLS
        #: The layout rows hostd would send for the spec's secrets (none: each is a raw file at /run/secrets/<name>).
        self.layout: tuple = ()

    def hand_over(self, room, spec, ticket, trace):
        self.asked.append((room, spec.plugin, spec.spec_digest, spec.secret_names, ticket, trace, spec.image))
        if self.refuse:
            raise Refused("secret_refused", self.refuse)
        if self.fail:
            raise SecretsUnavailable(self.fail)
        return Handover({name: self.values[name] for name in spec.secret_names}, self.tools, self.layout)


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fake_docker():
    docker = FakeDocker()
    docker.holding |= {IMAGE, OTHER_IMAGE}
    return docker


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def journal(tmp_path):
    return SqliteJournal(tmp_path / "rooms")


@pytest.fixture
def vault():
    return FakeVault()


@pytest.fixture
def policy():
    return Policy(gate_image=GATE_IMAGE)


def wiring(**change) -> dict:
    """What a broker is wired to besides its engine, journal, policy and vault."""
    return {"bridge": FakeBridge(), "plugins": FakePlugins(DIGEST, keys={OTHER: OTHER_KEY}), "exec_key": SIGNER.public_key(),
            "clean": outputfilter.strip_secrets, "probe_image": GATE_IMAGE, **change}


def make_broker(fake_docker, journal, clock, policy, vault, *, first_id: int = 1, **change) -> Broker:
    """Room ids count up from `first_id`: two brokers over one engine and one journal take different ones."""
    ids = (f"{n:016x}" for n in itertools.count(first_id))
    engine = DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE, egress=journal.egress, clock=clock)
    return Broker(engine, journal, policy, vault, clock=clock, new_id=lambda: next(ids), egress=journal.egress, **wiring(**change))


@pytest.fixture
def fake_bridge():
    return FakeBridge()


@pytest.fixture
def fake_plugins():
    return FakePlugins(DIGEST, keys={OTHER: OTHER_KEY})


@pytest.fixture
def broker(fake_docker, journal, clock, policy, vault, fake_bridge, fake_plugins):
    return make_broker(fake_docker, journal, clock, policy, vault, bridge=fake_bridge, plugins=fake_plugins)


REPO = Path(__file__).resolve().parents[2]
BUILD_BASE = "python:3.13-slim@sha256:" + "b" * 64
LOCK_BASE = "ghcr.io/example/uv@sha256:" + "c" * 64
REGISTRY = ("files.pythonhosted.org", "pypi.org")
HASH = "--hash=sha256:" + "d" * 64
OCI = {"kind": "oci", "ref": "mcp/filesystem", "digest": "sha256:" + "e" * 64}
PYPI = {"kind": "pypi", "ref": "workspace-mcp==2.2.1", "extra": ["pysocks==1.7.1"]}
NPM_BUILD_BASE = "node:24-slim@sha256:" + "1" * 64
NPM_LOCK_BASE = "node:24-slim@sha256:" + "2" * 64
NPM_REGISTRY = ("registry.npmjs.org",)
GATE_IMAGE = "busybox:1.37.0-musl@sha256:" + "6" * 64
#: The pin after a bump of `bases.json`.
NEXT_GATE_IMAGE = "busybox:1.38.0-musl@sha256:" + "7" * 64
NPM = {"kind": "npm", "ref": "@example/server@1.2.3"}
INTEGRITY = "sha512-" + "A" * 86 + "=="


def the_lock(pins, *more: str) -> str:
    """What `uv pip compile --generate-hashes` prints for `pins` and whatever else they pull in."""
    entries = [f"{pin} \\\n    {HASH}" for pin in [*pins, *more]]
    return "\n".join(entries) + "\n"


def lock_room_says(text: str | None = None, code: int = 0, err: str = ""):
    """A lock room that exits with `text` (by default the lock of the pins it was given) on stdout."""
    def run(box):
        pins = box.kwargs["command"][4:]
        return code, (the_lock(pins, "certifi==2026.1.1") if text is None else text).encode(), err.encode()
    return run


def npm_entry(name: str, version: str, **more) -> dict:
    """One `packages` entry as `npm install --package-lock-only` writes it for a registry package."""
    tarball = f"https://registry.npmjs.org/{name}/-/{name.rpartition('/')[2]}-{version}.tgz"
    return {"version": version, "resolved": tarball, "integrity": INTEGRITY, "license": "MIT", **more}


def npm_lock_of(pins, *more: str) -> dict:
    """The lockfile (version 3) for `pins` (name@version, the root's dependencies) and whatever else they pull in (`more`)."""
    named = [pin.rpartition("@")[::2] for pin in [*pins, *more]]
    packages = {"": {"dependencies": dict(pin.rpartition("@")[::2] for pin in pins)},
                **{f"node_modules/{name}": npm_entry(name, version) for name, version in named}}
    return {"name": "w", "lockfileVersion": 3, "requires": True, "packages": packages}


def the_npm_lock(pins, *more: str) -> str:
    return json.dumps(npm_lock_of(pins, *more), indent=2) + "\n"


def npm_lock_room_says(text: str | None = None, code: int = 0, err: str = ""):
    """A lock room that exits with `text` (by default the lock of the pins it was given) on stdout."""
    def run(box):
        pins = box.kwargs["command"][4:]
        return code, (the_npm_lock(pins, "@example/helper@0.4.1") if text is None else text).encode(), err.encode()
    return run


@pytest.fixture
def bases():
    return Bases(pypi=PypiBase(python="3.13", build=BUILD_BASE, lock=LOCK_BASE, hosts=REGISTRY),
                 npm=NpmBase(build=NPM_BUILD_BASE, lock=NPM_LOCK_BASE, hosts=NPM_REGISTRY), gate=GateBase(image=GATE_IMAGE))


@pytest.fixture
def packages(broker, bases):
    return Packages(broker, bases)


@pytest.fixture
def images(broker, fake_docker, journal, bases):
    templates = {kind: (REPO / "config" / "plugins" / f"{kind}.Dockerfile").read_bytes() for kind in ("pypi", "npm")}
    fake_docker.run = lock_room_says()
    return Images(broker, DockerEngine(client=fake_docker, owner=OWNER, gate_image=GATE_IMAGE), bases, templates, journal)
