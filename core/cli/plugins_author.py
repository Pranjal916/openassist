"""A plugin author's verbs, on the author's own machine and with no console: `openassist plugins validate <dir|tgz> [--json]` (`lint` is its
other name), `openassist plugins pack <dir> [--out DIR]` and `openassist plugins pin <https url>`.

validate runs what an install runs on the bytes, offline: the tarball reader, each file's closed parse, the cross-file and install rules
(`core.plugins.app.lint.rules`), the space rules (`core.spaces.domain.packaged`) and skill frontmatter. One line per problem,
`<file>: <field>: <what is wrong> (<how to fix>)`, or the card's summary; `--json` for CI. A folder is validated as the tarball `pack`
makes; a tarball is held to `pack`'s net. Exit 0 clean, 1 with problems.

pack takes the format's files only (`collect`): `plugin.json`, `mcp.json`, `io.openassist/`, `skills/`, a top-level `README*` or
`LICENSE*`, less ignored files. It holds back what looks like a secret, as a net (`packcheck`): dotfiles, key-named files, credentials,
databases, vault or infrastructure state, `node_modules/`, archives, links, credential-like text or an `mcp.json` value refuse the pack,
naming file and line, never the content. `--allow-file PATH` ships one such file (never a link, archive or `mcp.json` value), loudly.
Files are listed with sizes first; the tarball (`tarball.pack`) is reproducible.

pin downloads the URL as the console's fetch room will (no redirects, same ceiling), validates it and prints
`package:<url>#sha256=<hex>`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.cli import packcheck
from core.plugins.app import lint
from core.plugins.domain import tarball
from core.spaces.app.route import can
from core.spaces.domain import packaged
from core.spaces.domain.manifest import parse as space_parse
from core.util import shape
from core.workload.fetch import MAX_BYTES
from core.util.fingerprint import sha256_hex

__all__ = ["ACTIONS", "Collected", "collect", "net"]

OK, PROBLEMS = 0, 1
#: How long `pin` waits for the whole download: the console's fetch is no more patient.
FETCH_S = 30
_CODELOAD = "https://codeload.github.com/<owner>/<repo>/tar.gz/refs/tags/<tag>"
#: The files the format defines: these two at the top, every file under these two folders, and a README or licence at the top.
_TOP, _TREES = ("plugin.json", "mcp.json"), ("io.openassist", "skills")
_LOOSE = re.compile(r"(?i)(readme|license|licence)(\.[a-z0-9]{1,8})?")
@dataclass(frozen=True)
class Collected:
    """What `pack` would ship from a folder (`files`), what it leaves out because the format does not define it or an ignore file names it
    (`left_out`), why it refuses to ship at all (`refused`), and the files shipped although they look like a credential, because the author
    named each one (`allowed`)."""

    files: dict[str, bytes]
    left_out: tuple[str, ...]
    refused: tuple[lint.Problem, ...]
    allowed: tuple[str, ...] = ()
    #: Why git could not say what it ignores, when it is there and could not (the hand-read rules stood in); `""` when it said or is not there.
    git_unread: str = ""


def _shipped(path: str) -> bool:
    top, slash, _ = path.partition("/")
    return (not slash and (path in _TOP or bool(_LOOSE.fullmatch(path)))) or (bool(slash) and top in _TREES)


def _unsafe(path: str, link: bool, allowed: frozenset[str]) -> lint.Problem | None:
    parts = path.split("/")
    if link:
        return lint.Problem(path, "(file)", "is a link, which pack never follows", "copy the file in its place")
    if any(packcheck.archive(part) for part in parts):
        return lint.Problem(path, "(file)", "is an archive, which pack never ships (a pack's own output is one)",
                            "move it out of the package folder, and pack with --out outside io.openassist/ and skills/")
    if path in allowed:
        return None
    if any(part.startswith(".") for part in parts):
        return lint.Problem(path, "(file)", "is a dotfile, which pack never ships", "move it out of the package folder")
    if any(packcheck.secret_name(part) for part in parts):
        return lint.Problem(path, "(file)", "has the name of a key, a secret, a database or a dependency folder, which pack never ships",
                            "move it out of the package folder")
    return None


def _held(path: str, body: bytes, allowed: frozenset[str]) -> list[lint.Problem]:
    """The problems of a file's bytes: an archive by its first bytes (whatever its name and `--allow-file` say), a credential typed into
    `mcp.json` (by its structure, and any token-shaped value in it, whatever `--allow-file` says), else the first credential's shape in its
    text or, for a document that is a zip, in its members, naming the file and the line and never a byte of what it holds."""
    name = path.rpartition("/")[2]
    kind = packcheck.packed(body)
    if kind is not None and not (kind == "zip" and packcheck.document(name)):
        return [lint.Problem(path, "(file)", f"is a {kind} archive or compressed stream by its first bytes, which pack never ships, whatever "
                             "its name", "ship the files themselves, uncompressed, or move it out of the package folder")]
    if path == "mcp.json":
        typed = [lint.Problem(path, field, f"types in a value for {var}, which names a credential, and pack never ships one" if why == "name"
                              else f"holds what looks like a token-shaped value for {var}, which pack never ships under any name",
                              f"leave it out of mcp.json (or write ${{{var}}}) and declare a secret with var {var} in io.openassist/permissions.json: "
                              "the owner types it on the card") for field, var, why in packcheck.held_launch(body)]
        if typed:
            return typed
        if path in allowed and (shape := packcheck.shaped(body)) is not None:
            return [lint.Problem(path, f"line {shape[1]}", f"holds what looks like {shape[0]}, which pack never ships, --allow-file or not",
                                 "take it out and have the owner type it on the card")]
    if path in allowed:
        return []
    if kind is not None:
        try:
            inside = packcheck.held_inside(body)
        except ValueError:
            return [lint.Problem(path, "(file)", "is a document that does not read as one, so pack cannot look inside it and never ships it",
                                 "save it again, or move it out of the package folder")]
        if inside is not None:
            member, what, line = inside
            return [lint.Problem(path, f"{member}: line {line}", f"holds what looks like {what}, which pack never ships",
                                 f"take it out and have the owner type it on the card; if it is not a credential, pack with --allow-file {path}")]
        return []
    if (found := packcheck.held(body)) is None:
        return []
    what, line = found
    return [lint.Problem(path, f"line {line}", f"holds what looks like {what}, which pack never ships",
                         f"take it out and have the owner type it on the card; if it is not a credential, pack with --allow-file {path}")]


def net(files: Mapping[str, bytes], allow: Collection[str] = ()) -> list[lint.Problem]:
    """What `collect` refuses, over a package already made (a `.tgz` that `validate` or `pin` reads, which `pack` may never have made): a
    dotfile, a name that is a key, a secret or an archive, an archive by its bytes and a credential in the text or in `mcp.json`. Only the
    files the format defines are read, as `collect` takes only those: a tag's tarball also holds the repository's own files, which an install
    never reads."""
    allowed = frozenset(allow)
    out: list[lint.Problem] = []
    for path, body in sorted(files.items()):
        if not _shipped(path):
            continue
        if problem := _unsafe(path, False, allowed):
            out.append(problem)
        else:
            out += _held(path, body, allowed)
    return out


def _hand_ignored(rules: list[packcheck.Rule], path: str, folder: bool) -> bool:
    """Whether a hand-read rule leaves out `path` or a folder it is in."""
    parts = path.split("/")
    return any(rule.hits("/".join(parts[:i]), i < len(parts) or folder) for i in range(1, len(parts) + 1) for rule in rules)


def collect(folder: Path, allow: Collection[str] = ()) -> Collected:
    """The files the format defines under `folder`, less what the author's ignore rules name (`packcheck`), read without following a link.
    `allow` names files the author vouches for that look like a credential by name or by text (never a link, a hard link, an archive or a
    credential typed into `mcp.json`); each is shipped and listed in `allowed`."""
    allowed = frozenset(allow)
    found: dict[str, tuple[bytes | None, list[lint.Problem]]] = {}
    refused_dirs: dict[str, lint.Problem] = {}
    left: set[str] = set()
    packrules: list[packcheck.Rule] = []
    gitrules: list[packcheck.Rule] = []
    for root, dirs, names in os.walk(folder, followlinks=False):
        here = Path(root).relative_to(folder).as_posix()
        here = "" if here == "." else here
        packrules += packcheck.rules_in(root, here, names, (".packignore",))
        gitrules += packcheck.rules_in(root, here, names, (".gitignore",))
        kept: list[str] = []
        for name in sorted(dirs):
            path = f"{here}/{name}" if here else name
            if not here and name not in _TREES:
                left.add(name + "/")
            elif _hand_ignored(packrules, path, True):
                left.add(path + "/")
            elif problem := _unsafe(path, os.path.islink(os.path.join(root, name)), allowed):
                refused_dirs[path] = problem
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            path = f"{here}/{name}" if here else name
            if name in packcheck.IGNORES or not _shipped(path) or _hand_ignored(packrules, path, False):
                left.add(path)
                continue
            full = os.path.join(root, name)
            if problem := _unsafe(path, os.path.islink(full), allowed):
                found[path] = (None, [problem])
            elif os.path.isfile(full):
                if os.stat(full).st_nlink > 1:
                    found[path] = (None, [lint.Problem(path, "(file)", "is a hard link, so its bytes may be a file outside the package, which pack "
                                                       "never follows", "copy the file in its place")])
                    continue
                body = Path(full).read_bytes()
                found[path] = (body, _held(path, body, allowed))
    candidates = [*found, *refused_dirs]
    ignored, git_unread = packcheck.git_ignored(folder, candidates)
    if ignored is None:
        ignored = {path for path in found if _hand_ignored(gitrules, path, False)} | {
            path for path in refused_dirs if _hand_ignored(gitrules, path, True)}
    files: dict[str, bytes] = {}
    refused: list[lint.Problem] = []
    for path in sorted(candidates):
        if path in ignored:
            left.add(path + ("/" if path in refused_dirs else ""))
        elif path in refused_dirs:
            refused.append(refused_dirs[path])
        elif found[path][1]:
            refused += found[path][1]
        elif found[path][0] is not None:
            files[path] = found[path][0]  # type: ignore[assignment]
    shipped = tuple(sorted(path for path in allowed if path in files))
    return Collected(files, tuple(sorted(left)), tuple(refused), shipped, git_unread)


def _can(space: Any) -> list[str]:
    """A package's space's card lines: a package's card names the area, so the author reads the line the owner will."""
    return can(space, area=True)


def _allowed(args: argparse.Namespace) -> tuple[str, ...]:
    return tuple(path.strip().removeprefix("./") for path in getattr(args, "allow_file", None) or ())


def _loud(collected: Collected | None) -> None:
    if collected is not None and collected.git_unread:
        _out(f"git could not say what it ignores here ({collected.git_unread}), so only the package's own .gitignore and .packignore were read.")
    for path in collected.allowed if collected else ():
        _out(f"SHIPPING {path} ALTHOUGH IT LOOKS LIKE A CREDENTIAL, because --allow-file names it: anyone who installs the package reads it.")


def _out(text: str = "") -> None:
    print(text)


def _problems(report: lint.Report) -> int:
    _out(f"{len(report.problems)} problem{'s' if len(report.problems) != 1 else ''}:")
    for problem in report.problems:
        _out(f"  {problem}")
    return PROBLEMS


def _clean(report: lint.Report) -> None:
    assert report.found is not None
    _out(f"ok  sha256 {report.sha256}")
    _out("The card the owner will see:")
    for line in lint.summary(report.found, _can):
        _out(f"  {line}")


def _read(target: str, allow: Collection[str] = ()) -> tuple[bytes, Collected | None] | lint.Problem:
    """The tarball `target` names, or the one `pack` makes of the folder it names, with what was collected."""
    path = Path(target)
    if path.is_dir():
        got = collect(path, allow)
        return tarball.pack(got.files), got
    if path.is_file():
        if path.stat().st_size > MAX_BYTES:
            return lint.Problem(target, "(archive)", f"is over {MAX_BYTES} bytes, which the console's fetch reads no more than",
                                "keep server source out of the package: publish the server as an npm, pypi or oci image")
        return path.read_bytes(), None
    return lint.Problem(target, "(file)", "is neither a folder nor a file", "name the package's folder or its .tgz")


def _check(target: str, allow: Collection[str] = ()) -> tuple[lint.Report, Collected | None]:
    got = _read(target, allow)
    if isinstance(got, lint.Problem):
        return lint.Report(None, (got,), ""), None
    data, collected = got
    # A FOLDER IS NETTED BY `collect`, AND A TARBALL HERE: one `pack` never made may carry what `collect` would have held back.
    files_rules = (lambda files: net(files, allow)) if collected is None else (lambda _: [])
    report = lint.check(data, space=space_parse, where=target, space_rules=packaged.refusals, file_rules=files_rules)
    if collected is not None and collected.refused:
        report = lint.Report(report.found, (*collected.refused, *report.problems), report.sha256)
    return report, collected


def _json(report: lint.Report, collected: Collected | None) -> None:
    print(json.dumps({"ok": not report.problems, "sha256": report.sha256,
                      "problems": [{"file": p.file, "field": p.field, "what": p.what, "fix": p.fix} for p in report.problems],
                      "card": lint.summary(report.found, _can) if report.found is not None and not report.problems else [],
                      "left_out": list(collected.left_out) if collected else [],
                      "allowed": list(collected.allowed) if collected else []}, indent=2))


def _validate(args: argparse.Namespace) -> int:
    if not args.target:
        return _usage("validate <dir|tgz> [--json] [--allow-file PATH]...")
    report, collected = _check(args.target, _allowed(args))
    if getattr(args, "json", False):
        _json(report, collected)
        return PROBLEMS if report.problems else OK
    if collected is not None and collected.left_out:
        _out(f"Not in the package (the format does not define them, or an ignore file names them): {', '.join(collected.left_out)}")
    _loud(collected)
    if report.problems:
        return _problems(report)
    _clean(report)
    return OK


def _inside_shipped(target: Path, out: Path) -> bool:
    """Whether `out` is a folder whose files the next pack of `target` would take: under `io.openassist/` or `skills/`."""
    where = out.resolve()
    return any(where == tree or tree in where.parents for tree in (target.resolve() / name for name in _TREES))


def _pack(args: argparse.Namespace) -> int:
    if not args.target or not Path(args.target).is_dir():
        return _usage("pack <dir> [--out DIR] [--allow-file PATH]...")
    folder = Path(args.out or ".")
    if _inside_shipped(Path(args.target), folder):
        _out(f"Not packed: --out {folder} is inside io.openassist/ or skills/, so the next pack would ship this one's tarball. "
             "Write it to the package's folder itself, or outside it.")
        return PROBLEMS
    report, collected = _check(args.target, _allowed(args))
    if report.problems or collected is None or report.found is None:
        _out("Not packed: the folder does not validate.")
        return _problems(report)
    data = tarball.pack(collected.files)
    _out("Packing:")
    for path, body in sorted(collected.files.items()):
        _out(f"  {len(body):>8}  {path}")
    _out("pack holds back what looks like a credential, but that check is a net, not a guarantee: you answer for every file listed above.")
    _loud(collected)
    if collected.left_out:
        _out(f"Left out (the format does not define them, or an ignore file names them): {', '.join(collected.left_out)}")
    try:
        shape.ensure_folder(folder)
        out = folder / f"{report.found.name}-{report.found.version or '0'}.tgz"
        out.write_bytes(data)
    except OSError as exc:
        _out(f"Not packed: {folder} could not be written ({exc.strerror or type(exc).__name__}). Pick a folder you can write with --out.")
        return PROBLEMS
    _out(f"wrote {out} ({len(data)} bytes)")
    _out(f"sha256 {sha256_hex(data)}")
    _out("Host it where an https URL answers 200 with these exact bytes, then: openassist plugins pin <that url>")
    return OK


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


def _download(url: str) -> bytes:
    """The bytes at `url`, as the console's fetch room reads them: one GET, no redirect, at most `MAX_BYTES`, within `FETCH_S` in all.
    `ValueError` with the reason and, in brackets, the fix."""
    opener = urllib.request.build_opener(_NoRedirect)
    deadline = time.monotonic() + FETCH_S
    data = b""
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "openassist-plugins-pin"}), timeout=FETCH_S) as answer:
            while len(data) <= MAX_BYTES and (chunk := answer.read(65536)):
                data += chunk
                if time.monotonic() > deadline:
                    raise ValueError(f"took over {FETCH_S} seconds to download (host it where it answers faster)")
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise ValueError(f"answers with a redirect (HTTP {exc.code}), and the console's fetch follows none "
                             f"(pin the address that answers 200; a GitHub tag's tarball does at {_CODELOAD})") from None
        raise ValueError(f"answers HTTP {exc.code} (pin a URL that answers 200 with the tarball)") from None
    except OSError as exc:
        raise ValueError(f"could not be read ({exc}) (check the address and that it is published)") from None
    if len(data) > MAX_BYTES:
        raise ValueError(f"is over {MAX_BYTES} bytes, which the console's fetch reads no more than "
                         "(keep server source out of the package: export-ignore it in .gitattributes)")
    return data


def _pin(args: argparse.Namespace) -> int:
    url = (args.target or "").strip()
    if not url:
        return _usage("pin <https url>")
    try:
        tarball.pin(f"package:{url}#sha256={'0' * 64}")
    except tarball.PackageRefused as exc:
        return _problems(lint.Report(None, (lint.Problem(url, "(url)", str(exc), "publish it at an https URL with no port, query or login"),), ""))
    try:
        data = _download(url)
    except ValueError as exc:
        what, _, fix = str(exc).rpartition(" (")
        return _problems(lint.Report(None, (lint.Problem(url, "(url)", what, fix.rstrip(")")),), ""))
    report = lint.check(data, space=space_parse, where=url, space_rules=packaged.refusals, file_rules=net)
    if report.problems:
        return _problems(report)
    _clean(report)
    _out("The source line the owner adds:")
    _out(f"  package:{url}#sha256={report.sha256}")
    return OK


def _usage(verb: str) -> int:
    print(f"  usage: openassist plugins {verb}", file=sys.stderr)
    return PROBLEMS


ACTIONS = {"validate": _validate, "lint": _validate, "pack": _pack, "pin": _pin}
