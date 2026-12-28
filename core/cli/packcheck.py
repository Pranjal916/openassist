"""What `openassist plugins pack` holds back from a package (`plugins_author.collect` asks): a file whose name or text looks like a credential,
a literal credential in `mcp.json`, and what the author's ignore rules name.

A net, not a guarantee: each rule is a shape; the author answers for the package, and `pack` lists every file first. Rules avoid
firing on ordinary packages (code that reads a secret, a README placeholder, `max_tokens`) so `--allow-file` does not become habit.

`mcp.json` is held by its structure and `--allow-file` never lets a value through: a private key or token-shaped value is refused
under any name; a credential-named `env` value, flag argument or positional `NAME=value` may only be empty, `{{account}}`, `${VAR}`
or `$VAR`. The owner supplies values through a `secrets` row in `io.openassist/permissions.json`.

An archive is known by its bytes as well as its name (`packed`), except zip-based documents (`.docx`, ...) whose members
`held_inside` reads. Ignore rules are git's own inside a work tree (`git check-ignore`); otherwise, or when git cannot say, the
`.gitignore` files are read by hand, only ever leaving out more than git would, and `pack` says so. `.packignore` is always read by hand.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path

__all__ = ["GIT_S", "IGNORES", "Rule", "archive", "document", "git_ignored", "held", "held_inside", "held_launch", "packed", "rules_in",
           "secret_name", "set_by_name", "shaped"]

#: The ignore files read in the folder they stand in; neither is ever shipped, and neither refuses the pack.
IGNORES = (".gitignore", ".packignore")
#: How long `git` may take to say what it ignores before the hand-read rules stand in.
GIT_S = 30

_DOCS = r"(?!(md|markdown|rst|html?|py|ts|tsx|js|jsx|css|go|rs|sh)$)"
#: A name that is a key, a credential, the product's own data or vault, infrastructure state or a dependency folder, wherever it is.
_SECRET_NAME = re.compile(
    r"(?i)(id_(rsa|dsa|ecdsa|ed25519)(\.pub)?|.+\.(pem|key|p12|pfx|p8|ppk|jks|keystore|kdbx|env|keytab|age|gpg|ovpn|tfstate|tfvars|sql)"
    r"|.+\.tfstate\.backup|credentials(\..+)?|secrets?(\..+)?|tokens?(\." + _DOCS + r"[^.]+)?|vault(\." + _DOCS + r"[^.]+)?"
    r"|(_|)(netrc|npmrc|pypirc|pgpass|htpasswd)|authorized_keys|known_hosts|kubeconfig|cookies(\.txt|\.sqlite)?"
    r"|(service[-_]?account|client[-_]?secrets?)([-_.].*)?\.json|.+\.(db|sqlite3?)(-wal|-shm|-journal)?|node_modules)")
_ARCHIVE = re.compile(r"(?i).+\.(tgz|tar|zip|7z|rar|tar\.(gz|xz|bz2|zst))")


#: An archive or a compressed stream by its first bytes, whatever its name says: a `notes.txt.gz`, a zip renamed `backup.bin`.
_MAGIC = ((b"\x1f\x8b", "gzip"), (b"PK\x03\x04", "zip"), (b"PK\x05\x06", "zip"), (b"PK\x07\x08", "zip"), (b"7z\xbc\xaf\x27\x1c", "7z"),
          (b"Rar!\x1a\x07", "rar"), (b"\xfd7zXZ\x00", "xz"), (b"\x28\xb5\x2f\xfd", "zstd"), (b"\x04\x22\x4d\x18", "lz4"), (b"MSCF", "cab"))
_BZIP2 = re.compile(rb"BZh[1-9]1AY&SY")
#: A document whose format is a zip (an office file, an ebook): its members are read, not refused as an archive.
_DOCUMENT = re.compile(r"(?i).+\.(docx|docm|xlsx|xlsm|pptx|pptm|odt|ods|odp|odg|epub)")
#: How much of a document's members `held_inside` reads, so a zip bomb reads no further.
_INSIDE_BYTES = 32 * 1024 * 1024


def packed(body: bytes) -> str | None:
    """The kind of archive or compressed stream `body` is by its first bytes (a tar by `ustar` at 257); `None` for anything else."""
    for magic, kind in _MAGIC:
        if body.startswith(magic):
            return kind
    if _BZIP2.match(body):
        return "bzip2"
    return "tar" if body[257:262] == b"ustar" else None


def document(part: str) -> bool:
    return bool(_DOCUMENT.fullmatch(part))


def held_inside(body: bytes) -> tuple[str, str, int] | None:
    """`held` over each member of the zip a document is: `(member, what, line)` of the first credential's shape. `ValueError` when it does
    not read as a zip, or holds more than `_INSIDE_BYTES` in all: what cannot be read is refused as an archive."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as zipped:
            left = _INSIDE_BYTES
            for info in zipped.infolist():
                if info.is_dir():
                    continue
                with zipped.open(info) as member:
                    inner = member.read(left + 1)
                left -= len(inner)
                if left < 0:
                    raise ValueError("over the bytes a document's members are read to")
                if found := held(inner):
                    return info.filename, *found
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, OSError, EOFError) as exc:
        raise ValueError(str(exc)) from None
    return None


def secret_name(part: str) -> bool:
    return bool(_SECRET_NAME.fullmatch(part))


def archive(part: str) -> bool:
    return bool(_ARCHIVE.fullmatch(part))


# ---------------------------------------------------------------------------------------------- a credential's name and a literal value

#: The words a credential's name is made of, as segments of the name (`API_KEY`, `apiKey`, `db-password`).
_ALONE = {"token", "secret", "password", "passwd", "pwd", "passphrase", "apikey", "credential", "credentials", "auth", "pat", "bearer"}
_PAIRED = {("api", "key"), ("private", "key"), ("access", "key"), ("secret", "key"), ("client", "secret"), ("auth", "token"),
           ("signing", "key"), ("license", "key"), ("master", "key"), ("encryption", "key")}
#: A last segment that makes the name about a credential rather than one: where to get it, what it is called, how long it is.
_ABOUT = {"endpoint", "url", "uri", "name", "file", "path", "field", "type", "id", "count", "limit", "length", "size", "dir", "header",
          "env", "var", "prefix", "kind", "label", "mode", "ttl", "expiry", "expires", "lifetime", "scope", "scopes", "hint", "set", "required",
          "encryption", "hash", "algorithm", "method", "provider", "backend", "store", "source", "ref", "format", "version", "policy", "flow"}
_PLACEHOLDER = re.compile(r"(?i)your|example|changeme|change_me|placeholder|redacted|dummy|replace|here|todo|xxx|\.\.\.|\*\*\*|<|>")


def _segments(name: str) -> list[str]:
    """The words of `name`, a number on the last one dropped (`api_key2`, `TOKEN_2` are `api_key`, `token`)."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    parts = [part.lower() for part in re.split(r"[^A-Za-z0-9]+", spaced) if part]
    if parts and (last := parts[-1].rstrip("0123456789")) != parts[-1]:
        parts = parts[:-1] + ([last] if last else [])
    return parts


def credential(name: str) -> bool:
    """Whether `name` (an environment variable, a key, a field) names a credential."""
    parts = _segments(name)
    if not parts or parts[-1] in _ABOUT:
        return False
    return any(part in _ALONE for part in parts) or any(pair in _PAIRED for pair in zip(parts, parts[1:], strict=False)) or parts == ["key"]


def literal(value: str, *, quoted: bool) -> bool:
    """Whether `value` is a credential typed in, and not code that reads one, a reference the installer fills in or a placeholder."""
    value = value.strip()
    if len(value) < 8 or value[0] in "$<{%(@[" or any(ch.isspace() for ch in value):
        return False
    if not quoted and any(ch in value for ch in "([.)"):
        return False
    if len(set(value.lower())) <= 2 or _PLACEHOLDER.search(value):
        return False
    return any(ch.isdigit() for ch in value) or (len(value) >= 16 and value.lower() != value and value.upper() != value)


#: A value a credential's name is set to that is a word of code or config, not a credential: a type, a switch, a scheme, the name itself.
_WORDS = {"none", "null", "nil", "true", "false", "yes", "no", "on", "off", "str", "string", "bytes", "bool", "int", "optional", "required",
          "default", "bearer", "basic", "digest", "oauth", "oauth2", "token", "tokens", "password", "secret", "key", "apikey", "api_key", "env",
          "empty", "unset", "hidden", "masked", "disabled", "enabled", "sensitive", "secretstr"}
#: An unquoted name in snake case (`DEFAULT_TOKEN`, `token_v2`): a constant or a variable the code reads, not a value.
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*")
_WORDY = re.compile(r"[a-z]+([-_.:/][a-z]+)+")
_ESCAPES = re.compile(r"\\[nrt0]")
_PASSWORDS = (["password"], ["passphrase"], ["passwd"], ["pwd"], ["pass"])
_PASSPHRASE = re.compile(r"[a-z0-9]+([ ][a-z0-9]+){2,}")


def set_by_name(name: str, value: str, *, quoted: bool) -> bool:
    """Whether `value`, which the credential's name `name` is set to, is the credential typed in: `literal`, or a shorter one with a digit
    (`hunt3r7`), a long one in lower case only, or a quoted passphrase of plain words set by a password's name. Not a reference (`$VAR`,
    `{{account}}`, `<key>`), a path, an address, a placeholder, a word of code (`str`, `none`, `SecretStr`), a dotted or dashed name
    (`models.background`), a date or a number, an attribute (`settings.token`) or a call. A name that is `key` alone (a JSON key, a sort key)
    is held to `literal` only."""
    value = _ESCAPES.sub(" ", value).strip()
    if not value or value[0] in "$<{%(@[/~." or value.lower() in _WORDS or len(set(value.lower())) <= 2 or _PLACEHOLDER.search(value):
        return False
    if "://" in value or "${" in value or "{{" in value or (not quoted and (any(ch in value for ch in "([).") or (len(value) < 16 and _IDENT.fullmatch(value)))):
        return False
    letters, digits = any(ch.isalpha() for ch in value), any(ch.isdigit() for ch in value)
    if not letters and len(value) < 16:
        return False
    if literal(value, quoted=quoted) or _segments(name) == ["key"]:
        return literal(value, quoted=quoted)
    if any(ch.isspace() for ch in value):
        return quoted and len(value) >= 12 and bool(_PASSPHRASE.fullmatch(value)) and _segments(name)[-1:] in _PASSWORDS
    if len(value) >= 16:
        return not _WORDY.fullmatch(value) and (quoted or digits or not value.isalpha() or value.islower())
    return len(value) >= 6 and digits


# ---------------------------------------------------------------------------------------------- what a file's text may not hold

_NAME = r"[A-Za-z_][A-Za-z0-9_.-]*"
_VALUE = r"(?:\"([^\"\n]*)\"|'([^'\n]*)'|([^\s\"'`#;,\\]+))"
#: `NAME=value`, `export NAME=value`, `name = "value"`, `name: value`: a line that sets a name, in shell, `.env`, ini, toml, python or yaml.
_ASSIGN = re.compile(r"(?m)^[ \t]*(?:export[ \t]+|-[ \t]+)?[\"']?(" + _NAME + r")[\"']?[ \t]*[:=][ \t]*" + _VALUE)
#: `NAME=value` with nothing between anywhere in a line: `docker run -e NAME=value`, `env NAME=value cmd`, a keyword argument, a query, a
#: positional argument in a one-line `mcp.json`.
_SETS = re.compile(r"(?<![\w.$])(" + _NAME + r")=" + _VALUE)
#: A quoted value set anywhere in a line: `"name": "value"` (JSON), `{'name': 'value'}`, `const NAME = "value"`, `name := "value"` (Go),
#: `{ name: 'value' }` (JS), `f(name = "value")`.
_INLINE = re.compile(r"(?<![\w.$-])[\"'`]?(" + _NAME + r")[\"'`]?[ \t]*(?::=|=|:)[ \t]*([\"'`])((?:(?!\2)[^\\\n]|\\.)*)\2")
#: A YAML block scalar: `name: |` (or `>`, with its indicators), the value on the lines below, indented further.
_BLOCK = re.compile(r"(?m)^([ \t]*)(?:-[ \t]+)?[\"']?(" + _NAME + r")[\"']?[ \t]*:[ \t]*[|>][-+0-9]*[ \t]*(?:#[^\n]*)?\n(?:[ \t]*\n)*([ \t]+)(\S[^\n]*)")
_SHAPES = (
    ("a private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----|PuTTY-User-Key-File-\d")),
    ("a token-shaped value", re.compile(
        r"\b(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{40,}|\bglpat-[A-Za-z0-9_-]{20,}|\bxox[baprs]-[A-Za-z0-9-]{10,}"
        r"|\bsk-(?:live|test|proj|ant|or)[-_][A-Za-z0-9_-]{16,}|\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}|\bhf_[A-Za-z0-9]{30,}|\bnpm_[A-Za-z0-9]{36}"
        r"|\bAKIA[0-9A-Z]{16}\b|\bAIza[0-9A-Za-z_-]{35}|\bpypi-AgEI[A-Za-z0-9_-]{50,}"
        r"|\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
)
_SK = re.compile(r"\bsk-[A-Za-z0-9]{20,}")
_BEARER = re.compile(r"(?i)\bbearer[ \t]+([A-Za-z0-9._~+/-]{16,}=*)")
_USERINFO = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@\"']+:([^/\s@\"']+)@")
#: A PEM in base64 (a kubeconfig's `client-key-data`): `-----BEGIN` encodes to this at the start of a run.
_B64_PEM = re.compile(r"LS0tLS1CRUdJTi[A-Za-z0-9+/=]{20,}")


def _text(body: bytes) -> str:
    if body.startswith((b"\xff\xfe", b"\xfe\xff")):
        return body.decode("utf-16", errors="replace")
    return body.decode("utf-8-sig", errors="replace")


def _line(text: str, at: int) -> int:
    return text.count("\n", 0, at) + 1


def _shaped(text: str) -> tuple[str, int] | None:
    """The first private key or token-shaped value in `text`, whatever name it is under, and its line."""
    for what, shape in _SHAPES:
        if found := shape.search(text):
            return what, _line(text, found.start())
    for found in _SK.finditer(text):
        if any(ch.isdigit() for ch in found.group()):
            return "a token-shaped value", _line(text, found.start())
    for found in _B64_PEM.finditer(text):
        run = found.group()
        try:
            decoded = base64.b64decode(run[: len(run) // 4 * 4] or "", validate=False)
        except (binascii.Error, ValueError):
            continue
        if b"PRIVATE KEY" in decoded:
            return "a private key in base64", _line(text, found.start())
    return None


def shaped(body: bytes) -> tuple[str, int] | None:
    """`held`'s shapes that hold under any name (a private key, a token-shaped value): what `--allow-file mcp.json` still refuses."""
    return _shaped(_text(body))


def _value(found: re.Match[str], first: int) -> tuple[str, bool]:
    """The value of a `_VALUE` match whose groups start at `first`, and whether it was quoted."""
    quoted = found.group(first) if found.group(first) is not None else found.group(first + 1)
    return (quoted, True) if quoted is not None else (found.group(first + 2), False)


def held(body: bytes) -> tuple[str, int] | None:
    """What credential's shape `body` holds and on which line, the first one found; `None` when none is. Never the value."""
    text = _text(body)
    if found_shape := _shaped(text):
        return found_shape
    for found in _BEARER.finditer(text):
        if literal(found.group(1), quoted=True):
            return "a bearer token", _line(text, found.start())
    for found in _USERINFO.finditer(text):
        if literal(found.group(1), quoted=True) or (len(found.group(1)) >= 6 and not _PLACEHOLDER.search(found.group(1))
                                                     and found.group(1)[0] not in "${<%"):
            return "a password in an address", _line(text, found.start())
    for pattern in (_ASSIGN, _SETS):
        for found in pattern.finditer(text):
            value, quoted = _value(found, 2)
            if credential(found.group(1)) and set_by_name(found.group(1), value, quoted=quoted):
                return "a credential set by name", _line(text, found.start())
    for found in _INLINE.finditer(text):
        if credential(found.group(1)) and set_by_name(found.group(1), found.group(3), quoted=True):
            return "a credential set by name", _line(text, found.start())
    for found in _BLOCK.finditer(text):
        if len(found.group(3)) > len(found.group(1)) and credential(found.group(2)) and set_by_name(found.group(2), found.group(4), quoted=True):
            return "a credential set by name", _line(text, found.start())
    return None


#: A value `mcp.json` may set a credential's name to: the owner's account, or a reference to a variable, which the installer fills in.
_REFERENCE = re.compile(r"\{\{account\}\}|\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*")
_VAR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.DOTALL)


def _typed(value: str) -> bool:
    return bool(value.strip()) and not _REFERENCE.fullmatch(value.strip())


def held_launch(body: bytes) -> list[tuple[str, str, str]]:
    """Each `(field, name, why)` of `mcp.json` that types a credential in. `why` is `"token"` for a private key or a token-shaped value in an
    `env` value or an argument, under any name; `"name"` for a value set by a name that says credential (an `env` value, an argument that
    sets such a flag, `--api-key=<value>` or `--api-key <value>`, or a positional `NAME=<value>`, as `docker -e` takes it). A credential's
    name may be set to nothing, `{{account}}`, `${VAR}` or `$VAR`. An unreadable `mcp.json` is the parse's to refuse, so nothing here."""
    try:
        servers = json.loads(_text(body)).get("mcpServers", {})
    except (ValueError, AttributeError):
        return []
    out: list[tuple[str, str, str]] = []
    for server, launch in servers.items() if isinstance(servers, dict) else ():
        if not isinstance(launch, dict):
            continue
        env = launch.get("env", {})
        for name, value in env.items() if isinstance(env, dict) else ():
            if not isinstance(value, str):
                continue
            if _shaped(value):
                out.append((f"mcpServers.{server}.env.{name}", str(name), "token"))
            elif credential(str(name)) and _typed(value):
                out.append((f"mcpServers.{server}.env.{name}", str(name), "name"))
        args = [str(a) for a in launch.get("args", []) if isinstance(a, str)] if isinstance(launch.get("args"), list) else []
        for i, arg in enumerate(args):
            if _shaped(arg):
                out.append((f"mcpServers.{server}.args", arg.partition("=")[0] if arg.startswith("-") else "args", "token"))
                continue
            flag, eq, value = arg.partition("=")
            if flag.startswith("-") and credential(flag.lstrip("-")):
                given = value if eq else (args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("-") else "")
                if _typed(given):
                    out.append((f"mcpServers.{server}.args", flag, "name"))
                continue
            for setting in (arg, value if flag.startswith("-") and eq else ""):
                if (found := _VAR.fullmatch(setting)) and credential(found.group(1)) and _typed(found.group(2)):
                    out.append((f"mcpServers.{server}.args", found.group(1), "name"))
    return out


# ---------------------------------------------------------------------------------------------- ignore rules


@dataclass(frozen=True)
class Rule:
    """One line of an ignore file standing in `base` (`""` for the package's folder), read so that it only ever leaves out more than git:
    case is folded, `*` crosses `/`, and a `!` line is not read, so nothing an ignore file names comes back in."""

    base: str
    pattern: re.Pattern[str]
    anchored: bool
    folder_only: bool

    def hits(self, path: str, folder: bool) -> bool:
        if self.folder_only and not folder:
            return False
        if self.base and not path.startswith(self.base + "/"):
            return False
        rest = path[len(self.base) + 1:] if self.base else path
        return bool(self.pattern.fullmatch(rest if self.anchored else rest.rpartition("/")[2]))


def _regex(glob: str) -> re.Pattern[str]:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("/**", i) and i + 3 == len(glob):
            out, i = out + "(?:/.*)?", i + 3
        elif glob[i] == "*":
            out, i = out + ".*", i + 1
        elif glob[i] == "?":
            out, i = out + ".", i + 1
        elif glob[i] == "[" and (end := glob.find("]", i + 2)) != -1:
            body = glob[i + 1:end]
            body = body.replace("\\", "\\\\")
            out, i = out + "[" + ("^" + body[1:] if body[:1] in "!^" and body[1:] else body) + "]", end + 1
        elif glob[i] == "\\" and i + 1 < len(glob):
            out, i = out + re.escape(glob[i + 1]), i + 2
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out, re.IGNORECASE | re.DOTALL)


def rules_in(root: str, here: str, names: Collection[str], which: Iterable[str]) -> list[Rule]:
    """The rules of the ignore files `which` that stand in `root` (the package path `here`)."""
    out: list[Rule] = []
    for name in which:
        if name not in names or os.path.islink(os.path.join(root, name)):
            continue
        for line in Path(root, name).read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith(("#", "!")):
                continue
            folder_only = line.endswith("/")
            line = line.rstrip("/")
            anchored = "/" in line
            if line:
                out.append(Rule(here, _regex(line.lstrip("/")), anchored, folder_only))
    return out


def git_ignored(folder: Path, paths: Collection[str]) -> tuple[set[str] | None, str]:
    """Of `paths` (relative to `folder`), the ones git ignores, and `""`; `(None, "")` when `folder` is in no git work tree or git is not on
    the PATH, and `(None, why)` when git could not say (dubious ownership, a timeout), which `pack` says: the hand-read rules then stand in.
    Run with its arguments as a list, never through a shell, within `GIT_S`."""
    git = shutil.which("git")
    if git is None or not paths:
        return (None if git is None else set()), ""
    env = {**os.environ, "LC_ALL": "C"}
    try:
        inside = subprocess.run([git, "-C", str(folder), "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True,
                                timeout=GIT_S, check=False, env=env)
        if (inside.returncode != 0 and "not a git repository" in inside.stderr.lower()) or (inside.returncode == 0 and inside.stdout.strip() != "true"):
            return None, ""
        if inside.returncode != 0:
            return None, (inside.stderr.strip().splitlines() or [f"git rev-parse exited {inside.returncode}"])[0][:200]
        said = subprocess.run([git, "-C", str(folder), "check-ignore", "-z", "--stdin"], input="\0".join(paths) + "\0",
                              capture_output=True, text=True, timeout=GIT_S, check=False, env=env)
    except subprocess.TimeoutExpired:
        return None, f"git took over {GIT_S} seconds"
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"git could not run ({type(exc).__name__})"
    if said.returncode not in (0, 1):
        return None, (said.stderr.strip().splitlines() or [f"git check-ignore exited {said.returncode}"])[0][:200]
    return {path for path in said.stdout.split("\0") if path}, ""
