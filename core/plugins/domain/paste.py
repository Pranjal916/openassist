"""A pasted line: what a server's README gives, `npx`, `uvx` or `docker run`, or an `mcpServers` block naming one server.

It installs as an npm or pypi package at one exact version or an image by digest, through the registry install's path
(`registry.Resolved`). Its env values are dropped (each name is a vault field) and anything a room decides itself
(mounts, ports, networks, other launchers) refuses with its reason. A line naming no version is pinned at what its
package registry calls latest (`latest_url`, read through the edge by the install job), never installed unpinned.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from urllib.parse import quote

from core.plugins.domain.image import IMAGE_DIGEST, PACKAGE_REGISTRIES, Image, ImageKind, registry_of
from core.plugins.domain.launch import variable
from core.util import redact
from core.workload import trust
from core.plugins.domain.registry import _ARGUMENTS_MAX, Option, Resolved, ResolveError, _no, _word

__all__ = ["Line", "latest_of", "latest_url", "pasted", "resolved"]

_PASTE_MAX = 4096
_ENV_WORD = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=.*", re.S)
_OPERATORS = frozenset({";", "|", "||", "&", "&&", ">", ">>", "<", "2>", "2>&1"})
_NPM_NAME = re.compile(r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*")
_PYPI_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_EXACT = MappingProxyType({ImageKind.NPM: re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?"),
                          ImageKind.PYPI: re.compile(r"[0-9][A-Za-z0-9.+!_-]*")})
_DOCKER_FLAGS = frozenset({"-i", "-t", "-it", "-ti", "--interactive", "--tty", "--rm", "--init"})
_VARIABLES_MAX = 16
_HOSTED = "This is a hosted server reached by its URL, which has no room here yet."


@dataclass(frozen=True)
class Line:
    """What a pasted line asks a room to run: `package` at `version` (an image's `sha256:` digest; empty until looked up), the program uvx
    names, the arguments after it, and the names of its environment variables, whose pasted values are never kept."""

    kind: ImageKind
    package: str
    version: str
    program: str = ""
    arguments: tuple[str, ...] = ()
    variables: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        """The one spelling `pasted` reads back to this line: what the install's source and the spec's origin record."""
        if self.kind is ImageKind.NPM:
            run = ["npx", "-y", f"{self.package}@{self.version}"]
        elif self.kind is ImageKind.PYPI:
            pin = f"{self.package}=={self.version}"
            run = ["uvx", pin] if self.program == self.package else ["uvx", "--from", pin, self.program]
        else:
            run = ["docker", "run", "-i", "--rm", f"{self.package}@{self.version}"]
        return shlex.join([*(f"{name}=" for name in self.variables), *run, *self.arguments])


def _named(words: Sequence[str], variables: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The arguments and variable names as a room takes them; `not_installable` for any it cannot."""
    if len(words) > _ARGUMENTS_MAX or len(variables) > _VARIABLES_MAX:
        raise _no("This line gives more arguments or variables than a room is started with.")
    if any(word in _OPERATORS or "$(" in word or "`" in word for word in words):
        raise _no("This line joins commands with a shell (; | & > < or $(…)), which a room does not run: paste the one command.")
    arguments = tuple(_word(word) or "" for word in words)
    if "" in arguments:
        raise _no("This line has an empty argument, which a room is not started with.")
    if any(trust.flag(word) for word in arguments):
        raise _no("This line gives a flag that names a TLS trust store or turns certificate checks off, which a room never runs with: paste it without that flag.")
    if any(redact.of_text(word) != word for word in arguments):
        raise _no("This line gives something shaped like a key as an argument, which would be kept in plain sight: a key goes in the vault. "
                  "Give it as a variable (NAME=… before the command) and type it on the card.")
    try:
        return arguments, tuple(sorted({variable(name, "variable") for name in variables}))
    except ValueError:
        raise _no("This line names an environment variable a room cannot set (a proxy or TLS setting is the room's own).") from None


def _split(spec: str, kind: ImageKind) -> tuple[str, str]:
    """`name@version` (npm, scoped or not) or `name==version` (pypi, or uv's `name@version`) as the name and an exact version or none."""
    if kind is ImageKind.PYPI and "==" in spec:
        name, _, version = spec.partition("==")
    else:
        at = spec.find("@", 1)
        name, version = (spec[:at], spec[at + 1:]) if at > 0 else (spec, "")
    version = "" if version == "latest" else version
    if not (_NPM_NAME if kind is ImageKind.NPM else _PYPI_NAME).fullmatch(name):
        raise _no(f"{spec} is not a package name a room can build (no extras, URLs, paths or uppercase npm names).")
    if version and not _EXACT[kind].fullmatch(version):
        raise _no(f"{spec} names a range or a tag, which is not one version: name the version, like {name}{'@' if kind is ImageKind.NPM else '=='}1.2.3.")
    return name, version


def _npx(words: list[str], variables: list[str]) -> Line:
    while words[:1] in (["-y"], ["--yes"]):
        words = words[1:]
    if not words or words[0].startswith("-"):
        raise _no(f"npx is given {words[0] if words else 'nothing'} here; a room runs one package's own program: npx -y <package>@<version>.")
    name, version = _split(words[0], ImageKind.NPM)
    return Line(ImageKind.NPM, name, version, "", *_named(words[1:], variables))


def _uvx(words: list[str], variables: list[str]) -> Line:
    program = ""
    if words[:1] == ["--from"] and len(words) >= 3:
        spec, program, words = words[1], words[2], words[3:]
    elif words and not words[0].startswith("-"):
        spec, words = words[0], words[1:]
    else:
        raise _no(f"uvx is given {words[0] if words else 'nothing'} here; a room runs one package: uvx <package>==<version>, or uvx --from it <program>.")
    name, version = _split(spec, ImageKind.PYPI)
    if program and not _PYPI_NAME.fullmatch(program):
        raise _no(f"{program} is not a program name a room can run.")
    return Line(ImageKind.PYPI, name, version, program or name, *_named(words, variables))


def _docker(words: list[str], variables: list[str]) -> Line:
    while words and words[0].startswith("-"):
        flag = words.pop(0)
        if flag in ("-e", "--env") and words:
            flag = f"-e={words.pop(0)}"
        if flag.startswith(("-e=", "--env=")):
            variables.append(flag.partition("=")[2].partition("=")[0])
        elif flag not in _DOCKER_FLAGS:
            raise _no(f"This line gives docker {flag}, which a room decides itself (what it mounts, publishes or reaches): paste it without {flag}.")
    if not words:
        raise _no("This line names no image to run.")
    image, _, digest = words[0].partition("@")
    repository = re.sub(r":[^/]*$", "", image)
    if not re.fullmatch(IMAGE_DIGEST, digest):
        raise _no(f"{image} is named by a tag, which can change under it: add its digest, like {repository}@sha256:… (docker images --digests).")
    if registry_of(repository) not in PACKAGE_REGISTRIES:
        raise _no(f"{repository} is not on {' or '.join(PACKAGE_REGISTRIES)}, the registries an image you add is pulled from.")
    if len(words) < 2:
        raise _no("This image is started with no command on the line, and a room names the command it runs: add what its README gives after the image.")
    return Line(ImageKind.OCI, repository, digest, "", *_named(words[1:], variables))


def _block(text: str) -> tuple[list[str], list[str]]:
    """An `mcpServers` (or `servers`) block naming one server, as its words and variable names."""
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raise _no("This is not a whole JSON block: paste the mcpServers block as the README gives it.") from None
    servers = (raw.get("mcpServers") or raw.get("servers")) if isinstance(raw, Mapping) else None
    if not isinstance(servers, Mapping) or len(servers) != 1:
        raise _no("Paste a block that names one server under mcpServers.")
    (server,) = servers.values()
    if not isinstance(server, Mapping) or "url" in server or server.get("type", "stdio") != "stdio":
        raise _no(_HOSTED)
    command, args, env = server.get("command"), server.get("args", []), server.get("env", {})
    if not (isinstance(command, str) and isinstance(args, list) and all(isinstance(a, str) for a in args) and isinstance(env, Mapping)):
        raise _no("This block's command, args or env are not in the shape the README format gives them.")
    return [command, *args], [str(name) for name in env]


def pasted(text: object) -> Line:
    """The line a person pasted, read closed; `ResolveError` (`not_installable`) with a sentence for each way a room cannot run it."""
    if not isinstance(text, str) or not text.strip() or len(text) > _PASTE_MAX:
        raise _no(f"Paste the one line (or mcpServers block) a server's README gives, at most {_PASTE_MAX} characters.")
    text = text.strip()
    variables: list[str] = []
    if text.startswith("{"):
        words, variables = _block(text)
    else:
        try:
            words = shlex.split(text.replace("\\\n", " "))
        except ValueError:
            raise _no("This line has a quote that is never closed.") from None
        while words and (env := _ENV_WORD.fullmatch(words[0])):
            variables.append(env[1])
            words = words[1:]
    launcher = words[0].rpartition("/")[2] if words else ""
    if launcher in ("npx", "npx.cmd"):
        return _npx(words[1:], variables)
    if launcher == "uvx":
        return _uvx(words[1:], variables)
    if launcher == "docker" and words[1:2] == ["run"]:
        return _docker(words[2:], variables)
    if text.startswith(("http://", "https://")):
        raise _no(_HOSTED)
    raise _no("A line here starts with npx, uvx or docker run, as a server's README gives it: anything else runs a program a room does not have.")


_PACKAGE_HOSTS = MappingProxyType({ImageKind.NPM: "registry.npmjs.org", ImageKind.PYPI: "pypi.org"})


def latest_url(line: Line) -> str:
    """The one URL a line's latest version is read at: npm's record of the `latest` tag, or PyPI's JSON of the project."""
    if line.kind is ImageKind.NPM:
        return f"https://{_PACKAGE_HOSTS[line.kind]}/{quote(line.package, safe='@')}/latest"
    return f"https://{_PACKAGE_HOSTS[line.kind]}/pypi/{quote(line.package, safe='')}/json"


def latest_of(line: Line, answer: object) -> str:
    """The exact version `answer` (what `latest_url(line)` said, `None` for nothing there) names for the line's own package."""
    if answer is None:
        raise ResolveError("not_found", f"{line.package} is not on {_PACKAGE_HOSTS[line.kind]}.")
    record = answer.get("info") if line.kind is ImageKind.PYPI and isinstance(answer, Mapping) else answer
    named, version = (record.get("name"), record.get("version")) if isinstance(record, Mapping) else (None, None)
    same = (lambda name: re.sub(r"[-_.]+", "-", name).lower()) if line.kind is ImageKind.PYPI else str
    if not (isinstance(named, str) and isinstance(version, str) and same(named) == same(line.package)):
        raise ResolveError("different_server", f"{_PACKAGE_HOSTS[line.kind]} answered with another package than {line.package}, so nothing is pinned.")
    if not _EXACT[line.kind].fullmatch(version):
        raise _no(f"{line.package}'s latest version is not one a room can be pinned at: name the version on the line.")
    return version


def resolved(line: Line) -> Resolved:
    """The pinned line as a record the install path reads; a line with no version yet refuses (`unpinned`)."""
    if not line.version:
        raise ResolveError("unpinned", f"This line names no version of {line.package}, so nothing pins what would run.")
    oci = line.kind is ImageKind.OCI
    pin = {"digest": line.version} if oci else {"ref": f"{line.package}{'@' if line.kind is ImageKind.NPM else '=='}{line.version}"}
    try:
        image = Image.from_dict({"kind": line.kind.value, "ref": line.package, **pin})
    except ValueError:
        raise _no(f"{line.package} is not named the way a room's image is (lowercase, at one version).") from None
    parts = [part for part in re.split(r"[@/]", line.package) if part]
    space = parts[-2] if len(parts) > 1 else re.split(r"[^A-Za-z0-9]+", parts[-1])[0]
    return Resolved(f"{space}/{parts[-1]}", "" if oci else line.version, line.package, "", "active", image, line.arguments,
                    tuple(Option(name, True, True) for name in line.variables), line.version if oci else "sha256:" + hashlib.sha256(line.text.encode()).hexdigest(),
                    line=line.text, program=line.program)
