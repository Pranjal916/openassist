"""An npm lock is read as data, and the build is given what was read.

`npm ci` can fetch from a `resolved` URL, a `link`, a URL spec, or install without integrity, so the grammar is an
allowlist over lockfile v3: every entry an exact version with `sha512` integrity and an https tarball on the
registry's hosts, with only the keys `npm ci` reads, in registry shapes.

What is checked is what is built: the context carries a lock rebuilt from checked fields, never the room's bytes.
Metadata keys are dropped (`hasInstallScript` reported as `scripts_skipped`); unknown keys and install-widening ones
(`link`, `inBundle`, `bundleDependencies`, `hasShrinkwrap`) refuse. `package.json` holds only the pins. Codes match
the pypi grammar; messages carry no lock text but a plain unknown key name.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Any

from core.rooms.domain.lock import MAX_LOCK_BYTES, Lock, on_registry
from core.workload.spec import Refused
from core.util.fingerprint import sha256_hex

__all__ = ["ROOT_NAME", "check"]

#: What the build's own root package is called, in its `package.json` and in the lock's root entry.
ROOT_NAME = "oa-closure"
_NAME = r"(?:@[A-Za-z0-9][A-Za-z0-9._~-]{0,213}/)?[A-Za-z0-9][A-Za-z0-9._~-]{0,213}"
_PACKAGE = re.compile(_NAME)
#: Where an entry sits: `node_modules/<name>`, nested under another package's own `node_modules`.
_PATH = re.compile(rf"node_modules/{_NAME}(?:/node_modules/{_NAME})*")
_IDENTIFIERS = r"[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*"
_VERSION = re.compile(rf"[0-9]+\.[0-9]+\.[0-9]+(?:-{_IDENTIFIERS})?(?:\+{_IDENTIFIERS})?")
#: A dependency spec: a node-semver range, a dist-tag, or an `npm:` alias of either. No URL, git, workspace or path spec fits.
_PART = r"(?:[0-9]+|[xX*])"
_PARTIAL = rf"v?{_PART}(?:\.{_PART}(?:\.{_PART}(?:-{_IDENTIFIERS})?(?:\+{_IDENTIFIERS})?)?)?"
_COMPARATOR = rf"(?:(?:<=|>=|<|>|=|\^|~>|~) ?)?{_PARTIAL}"
_SET = rf"(?:{_PARTIAL} - {_PARTIAL}|{_COMPARATOR}(?: {_COMPARATOR})*)"
_RANGE = rf"{_SET}(?: ?\|\| ?{_SET})*"
_TAG = r"[A-Za-z][A-Za-z0-9_-]{0,63}"
_SPEC = re.compile(rf"(?=.{{1,128}}\Z)(?:{_RANGE}|{_TAG}|npm:{_NAME}@(?:{_RANGE}|{_TAG}))")
#: A spec ending like a tarball (npm-package-arg's pattern), which npm would read as a file.
_ARCHIVE = re.compile(r"\.(?:tgz|tar.gz|tar)\Z", re.I)
#: What an `engines` value says (`>=18`, `node >= 0.2.0`): a note npm only compares, never resolves.
_ENGINE_RANGE = re.compile(r"[A-Za-z0-9.^~<>=|*+_ -]{1,128}")
_INTEGRITY = re.compile(r"sha512-[A-Za-z0-9+/]{86}==")
_TARBALL = re.compile(r"https://[a-z0-9.-]+/[A-Za-z0-9._~%@+/-]+\.tgz")
_BIN_NAME = re.compile(r"[A-Za-z0-9_@~][A-Za-z0-9._@~+-]{0,213}")
_BIN_PATH = re.compile(r"(?:[A-Za-z0-9._@~+-]{1,214}/){0,15}[A-Za-z0-9._@~+-]{1,214}")
_ENGINE = re.compile(r"[A-Za-z0-9._-]{1,32}")
_PLATFORM = re.compile(r"!?[a-z0-9_-]{1,32}")
_MAX_LIST = 32
_INERT = frozenset({"license", "funding", "deprecated", "hasInstallScript", "workspaces"})
_PLAIN_KEY = re.compile(r"[A-Za-z]{1,40}")
_ROOT_KEYS = frozenset({"name", "version", "dependencies", "license"})
_TOP_KEYS = frozenset({"name", "version", "lockfileVersion", "requires", "packages"})


def _bad(what: str) -> Refused:
    return Refused("lock_malformed", f"the lock holds {what}")


def _missing(pin: str) -> Refused:
    return Refused("lock_missing_pin", f"the lock does not hold {pin}")


def _form(name: str, pattern: re.Pattern[str]) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        if not (isinstance(value, str) and pattern.fullmatch(value)):
            raise _bad(f"a {name} that is not of the form the build reads")
        return value

    return check


def _flag(value: Any) -> bool:
    if value is not True:
        raise _bad("a flag that is not true")
    return True


def _mapping(name: str, keys: re.Pattern[str], values: Callable[[Any], Any]) -> Callable[[Any], dict[str, Any]]:
    def check(value: Any) -> dict[str, Any]:
        if not isinstance(value, Mapping) or not all(keys.fullmatch(key) for key in value):
            raise _bad(f"a {name} that is not of the form the build reads")
        return {key: values(item) for key, item in value.items()}

    return check


def _strings(name: str, pattern: re.Pattern[str]) -> Callable[[Any], list[str]]:
    def check(value: Any) -> list[str]:
        if not (isinstance(value, list) and len(value) <= _MAX_LIST and all(isinstance(i, str) and pattern.fullmatch(i) for i in value)):
            raise _bad(f"a {name} that is not of the form the build reads")
        return list(value)

    return check


def _optional(value: Any) -> dict[str, bool]:
    if not (isinstance(value, Mapping) and set(value) == {"optional"} and isinstance(value["optional"], bool)):
        raise _bad("a peer dependency note that is not of the form the build reads")
    return {"optional": value["optional"]}


def _engines(value: Any) -> dict[str, str] | list[str]:
    """`{"node": ">=18"}`, or the list of `"node >= 0.2.0"` strings an old package wrote."""
    return _ENGINE_LIST(value) if isinstance(value, list) else _ENGINE_MAP(value)


def _spec(value: Any) -> str:
    if not (isinstance(value, str) and _SPEC.fullmatch(value)) or _ARCHIVE.search(value):
        raise _bad("a dependency spec that is not a semver range, a dist-tag or a registry alias")
    return value


def _bin_path(value: Any) -> str:
    if not (isinstance(value, str) and _BIN_PATH.fullmatch(value)) or ".." in value.split("/"):
        raise _bad("a bin that is not a plain path inside its package")
    return value


_DEPENDENCIES = _mapping("dependency list", _PACKAGE, _spec)
_ENGINE_MAP = _mapping("engines", _ENGINE, _form("engine range", _ENGINE_RANGE))
_ENGINE_LIST = _strings("engines list", _ENGINE_RANGE)
_PLATFORMS = _strings("platform list", _PLATFORM)
#: The keys `npm ci` reads from an entry, each with the check that returns the value to carry. `resolved` is judged apart, against the hosts.
_KEPT: Mapping[str, Callable[[Any], Any]] = MappingProxyType({
    "version": _form("version", _VERSION), "integrity": _form("integrity", _INTEGRITY), "name": _form("name", _PACKAGE),
    "dependencies": _DEPENDENCIES, "optionalDependencies": _DEPENDENCIES, "peerDependencies": _DEPENDENCIES,
    "peerDependenciesMeta": _mapping("peer dependency notes", _PACKAGE, _optional),
    "bin": _mapping("bin", _BIN_NAME, _bin_path), "engines": _engines,
    "os": _PLATFORMS, "cpu": _PLATFORMS, "libc": _PLATFORMS,
    "dev": _flag, "optional": _flag, "peer": _flag, "devOptional": _flag})


def _tarball(value: Any, hosts: tuple[str, ...]) -> str:
    """Anything with a scheme is judged by its host first, so a lock that points elsewhere is refused as that."""
    if not isinstance(value, str):
        raise _bad("a tarball that is not a URL")
    if "://" in value and not on_registry(value, hosts):
        raise Refused("lock_off_registry", f"the lock names a tarball off the registry hosts ({', '.join(hosts)})")
    if not (_TARBALL.fullmatch(value) and on_registry(value, hosts)):
        raise _bad("a tarball that is not a plain https URL to a .tgz on the registry")
    return value


def _entry(raw: Any, hosts: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise _bad("an entry that is not an object")
    if unread := sorted(set(raw) - _KEPT.keys() - _INERT - {"resolved"}):
        shown = unread[0] if _PLAIN_KEY.fullmatch(unread[0]) else "an unusual one"
        raise _bad(f"an entry key the build does not read ({shown})")
    if not {"version", "resolved", "integrity"} <= set(raw):
        raise _bad("an entry with no version, tarball and integrity")
    kept = {key: _KEPT[key](raw[key]) for key in raw if key in _KEPT}
    return {**kept, "resolved": _tarball(raw["resolved"], hosts)}


def _packages(text: str) -> Mapping[str, Any]:
    """The `packages` of a lockfile version 3, or `Refused`."""
    if len(text) > MAX_LOCK_BYTES:
        raise Refused("lock_too_large", f"the lock is over {MAX_LOCK_BYTES} bytes")
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        raise _bad("text that is not JSON") from None
    if not isinstance(document, Mapping) or set(document) - _TOP_KEYS:
        raise _bad("a top-level shape that is not lockfile version 3")
    if type(document.get("lockfileVersion")) is not int or document["lockfileVersion"] != 3 or document.get("requires") is not True:
        raise _bad("a lockfile that is not version 3")
    packages = document.get("packages")
    if not isinstance(packages, Mapping) or not packages:
        raise _bad("no packages")
    return packages


def _tree(packages: Mapping[str, Any], wanted: Mapping[str, str], hosts: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    """Every entry below the root, checked and carried. The root must depend on exactly `wanted`, and each of those is in the tree."""
    pins = ", ".join(f"{name}@{version}" for name, version in wanted.items())
    root = packages.get("")
    if root is None:
        raise _missing(pins)
    if not isinstance(root, Mapping) or set(root) - _ROOT_KEYS:
        raise _bad("a root with more than its dependencies")
    if root.get("dependencies") != wanted:
        raise _missing(pins)
    tree: dict[str, dict[str, Any]] = {}
    for path, raw in packages.items():
        if path:
            if not _PATH.fullmatch(path):
                raise _bad("an entry that is not at a node_modules path of plain package names")
            tree[path] = _entry(raw, hosts)
    for name, version in wanted.items():
        held = tree.get(f"node_modules/{name}")
        if held is None or held["version"] != version or "name" in held:
            raise _missing(f"{name}@{version}")
    return tree


def _scripts_skipped(packages: Mapping[str, Any]) -> tuple[str, ...]:
    """Packages declaring install scripts (left unrun), likely to fail at first start."""
    named = {path.rpartition("node_modules/")[2] for path, raw in packages.items() if path and raw.get("hasInstallScript") is True}
    return tuple(sorted(named))


def _bins(tree: Mapping[str, Mapping[str, Any]], wanted: Mapping[str, str]) -> dict[str, str]:
    """The commands the requested package declares, which `_tree` has checked is in the tree and whose `bin` it has held to plain paths."""
    return {command: path for name in wanted for command, path in tree[f"node_modules/{name}"].get("bin", {}).items()}


def _split(pin: str) -> tuple[str, str]:
    name, _, version = pin.rpartition("@")
    return name, version


def _canonical(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def check(text: str, pins: Iterable[str], hosts: Iterable[str]) -> Lock:
    """The lock to build from, or `Refused` (`lock_too_large`, `lock_malformed`, `lock_off_registry`, `lock_missing_pin`).

    The root must depend on exactly `pins`. Returns the context's `package.json` and rebuilt lock, the lock `text`,
    `scripts_skipped`, and the requested package's `bins`."""
    wanted = dict(_split(pin) for pin in pins)
    packages = _packages(text)
    tree = _tree(packages, wanted, tuple(hosts))
    root = {"name": ROOT_NAME, "version": "0.0.0"}
    lock = _canonical({**root, "lockfileVersion": 3, "requires": True, "packages": {"": {**root, "dependencies": wanted}, **tree}})
    manifest = _canonical({**root, "private": True, "dependencies": wanted})
    return Lock(lock.decode(), sha256_hex(lock), len(tree), {"package.json": manifest, "package-lock.json": lock},
                _scripts_skipped(packages), _bins(tree, wanted))
