"""A lock is read as data before anything is built from it.

pip reads options from stray hyphen tokens, does not join comments, and honours direct links without `--only-binary`,
so the grammar is an allowlist of `uv pip compile --generate-hashes` output: pinned `name==version`, optional plain
marker, `--hash=sha256:` tokens, or a direct https `.whl` link on the registry's hosts. Backslashes only end
non-comment lines; URLs are host-checked first. The build installs with `--require-hashes`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from core.workload.spec import Refused
from core.util.fingerprint import sha256_hex

__all__ = ["Lock", "MAX_LOCK_BYTES", "check", "on_registry"]

MAX_LOCK_BYTES = 512 * 1024
_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
_VERSION = r"[0-9][A-Za-z0-9.+!_]*"
#: A marker word never starts with a hyphen (pip reads that as an option) and has no `:` `/` `@` `\` `#` or `;`, so it holds no URL.
_WORD = r"[A-Za-z0-9_.'\"()<>=!~,*+]+(?:-[A-Za-z0-9_.'\"()<>=!~,*+]+)*"
_MARKER = rf"(?: +; +{_WORD}(?: +{_WORD})*)?"
_HASHES = r" +--hash=sha256:[0-9a-f]{64}"
_TAIL = rf"{_MARKER}(?:{_HASHES})+"
_PINNED = re.compile(rf"({_NAME})=={_VERSION}{_TAIL}")
_DIRECT = re.compile(rf"{_NAME} @ https://[a-z0-9.-]+/[A-Za-z0-9._~%+/-]*\.whl{_TAIL}")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S*")
_COMMENT = re.compile(r"\s*#")
_PIN = re.compile(rf"({_NAME})==(\S+)")


@dataclass(frozen=True)
class Lock:
    """`text` is what was checked and is built; `packages` its count; `files` the build context; `scripts_skipped` the
    install-script packages left unrun; `bins` an npm request's own programs."""

    text: str
    sha256: str
    packages: int
    files: Mapping[str, bytes] = field(default_factory=dict)
    scripts_skipped: tuple[str, ...] = ()
    bins: Mapping[str, str] = field(default_factory=dict)


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _logical(text: str) -> list[str]:
    """The lines pip reads, a trailing backslash joining the next; any other backslash is refused, as pip would read it differently."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    out: list[str] = []
    pending: list[str] = []
    for line in lines:
        if "\\" in line[:-1] or (line.endswith("\\") and _COMMENT.match(line)):
            raise Refused("lock_malformed", "the lock holds a backslash that is not the end of a line of an entry")
        if line.endswith("\\"):
            pending.append(line[:-1])
            continue
        out.append("".join(pending) + line)
        pending = []
    if pending:
        out.append("".join(pending))
    return [line.strip() for line in out if line.strip() and not _COMMENT.match(line)]


def on_registry(url: str, hosts: Iterable[str]) -> bool:
    """An https URL whose host is one of `hosts` exactly: no userinfo, no port, and one that does not parse is not on it."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname in set(hosts) and parts.netloc == parts.hostname


def _entries(lines: list[str]) -> dict[str, str]:
    """Package to version for the `==` entries; a line that is neither of the two allowed forms is refused."""
    held: dict[str, str] = {}
    for line in lines:
        found = _PINNED.fullmatch(line)
        if found:
            held[_normal(found.group(1))] = line.split("==", 1)[1].split()[0]
        elif not _DIRECT.fullmatch(line):
            raise Refused("lock_malformed", "the lock holds a line that is not a pinned, hashed requirement")
    return held


def check(text: str, pins: Iterable[str], hosts: Iterable[str]) -> Lock:
    """The checked lock, or `Refused` (`lock_too_large`, `lock_malformed`, `lock_off_registry`, `lock_missing_pin`)."""
    hosts = tuple(hosts)
    if len(text) > MAX_LOCK_BYTES:
        raise Refused("lock_too_large", f"the lock is over {MAX_LOCK_BYTES} bytes")
    if not text.isascii() or any(ord(c) < 32 and c != "\n" for c in text):
        raise Refused("lock_malformed", "the lock holds a byte a requirements file does not")
    lines = _logical(text)
    for line in lines:
        for found in _URL.findall(line):
            if not on_registry(found, hosts):
                raise Refused("lock_off_registry", f"the lock names a URL off the registry hosts ({', '.join(hosts)})")
    held = _entries(lines)
    for pin in pins:
        name, version = (m.groups() if (m := _PIN.fullmatch(pin)) else (pin, ""))
        if held.get(_normal(name)) != version:
            raise Refused("lock_missing_pin", f"the lock does not hold {pin}")
    return Lock(text, sha256_hex(text), len(lines), {"lock": text.encode()})
