"""Where each of a room's secrets is, and what its file holds (`docs/specs/plugins.md`).

**EVERY SECRET IS A FILE.** One 0400 file the room's uid owns, on a tmpfs, at the `path` of its layout row or, with none, at
`/run/secrets/<name>`. A path is under `/run/secrets` or under `/tmp` (when the server must write beside it) and nowhere else, so a
layout cannot name a place on the room's read-only root, and the one thing in it that varies, `{{account}}`, cannot choose a
directory. A secret with a `var` is exported by the gate from that file just before it execs the server (`engine.GATE`): the
variable is in the server's process and in nothing `docker inspect` can show.

**WHAT THE FILE HOLDS.** `raw` (or no template) is the secret itself: a typed token as typed, an OAuth grant's access token. Any
other template is JSON with the fields of its kind filled in, each escaped as JSON string content so a value cannot add a key:
`{{token}}` for both kinds, and for an `oauth` secret `{{account}}`, `{{scopes}}` (a JSON array, unquoted), `{{expiry}}`,
`{{client_id}}` and `{{client_secret}}`. The two client fields are placeholders (`NOT_A_CLIENT`): the OAuth client and the refresh
token never enter a room.

A row comes from the sealed spec by way of hostd, and is checked again here because this is the code that writes. A refusal names
the secret and the field and never a value. Values exist in a `Delivery` from `render` until the engine's upload and print nowhere.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from core.workload import egress, trust
from core.workload.spec import ENV_NAME, SECRET_NAME, SECRETS_DIR, Refused

__all__ = ["Delivery", "EXPIRY", "EXPORTS", "FIELDS", "File", "GRANT_KEYS", "KINDS", "MAX_TEMPLATE", "NOT_A_CLIENT", "NOTHING", "PATH", "Place", "RAW", "READY", "TMP_DIR",
           "check", "directories", "places", "render"]

TMP_DIR = "/tmp"
#: The last file uploaded: the gate starts the command when it is there. And the list it reads, before it, of `NAME path` lines.
READY = ".ready"
EXPORTS = ".exports"
RAW = "raw"
KINDS = ("token", "oauth")
MAX_TEMPLATE = 4096
#: A row's path as written: one of the two directories, then a name that may hold `{{account}}`. The schema's twin
#: (`contracts/workload-spec.schema.json`) is pinned in `tests/contract/test_workload_spec_schema.py`.
PATH = r"/(?:run/secrets|tmp)/[A-Za-z0-9._{}/-]+"
#: What `client_id` and `client_secret` hold in a template: a server that insists on the fields gets them, and nothing real.
NOT_A_CLIENT = "not-an-oauth-client"
#: The fields a template may name, by kind.
FIELDS = MappingProxyType({"token": frozenset({"token"}),
                            "oauth": frozenset({"token", "account", "scopes", "expiry", "client_id", "client_secret"})})
_PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
#: A mailbox, and nothing that is a path: the one value that names a directory entry.
_ACCOUNT = re.compile(r"[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9.-]{1,190}")
#: The grant hostd hands for an `oauth` secret is `contracts/room-oauth-grant.schema.json`: these four keys and no other, so that a
#: refresh token that found its way into the answer is refused here, and an expiry of this form (UTC, to the second, `Z` or no zone).
GRANT_KEYS = frozenset({"access_token", "scopes", "account", "expiry"})
EXPIRY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z?"
_SAMPLE: Mapping[str, Any] = MappingProxyType({
    "token": "t", "account": "a@example.test", "scopes": ["s"], "expiry": "2031-01-02T03:04:05", "client_id": NOT_A_CLIENT,
    "client_secret": NOT_A_CLIENT})


@dataclass(frozen=True)
class Place:
    """One secret's layout: what the sealed spec's row says, minus the service and scopes that are the card's."""

    name: str
    kind: str = "token"
    var: str = ""
    path: str = ""
    template: str = ""

    @classmethod
    def from_dict(cls, raw: object) -> Place:
        if not isinstance(raw, Mapping):
            raise ValueError("layout: not an object")
        unknown = [str(key) for key in raw if key not in ("name", "kind", "var", "path", "template")]
        if unknown or "name" not in raw or "kind" not in raw:
            raise ValueError("layout: a name and a kind, and var, path and template if any")
        for key, value in raw.items():
            if not isinstance(value, str):
                raise ValueError(f"{key}: not a string")
        place = cls(raw["name"], raw["kind"], raw.get("var", ""), raw.get("path", ""), raw.get("template", ""))
        check(place)
        return place

    def to_dict(self) -> dict[str, str]:
        out = {"name": self.name, "kind": self.kind}
        out.update({key: value for key in ("var", "path", "template") if (value := getattr(self, key))})
        return out


@dataclass(frozen=True)
class File:
    """A file of the room: 0400 and the room's, under `/run/secrets` or `/tmp`."""

    path: str
    content: str = field(repr=False)


@dataclass(frozen=True)
class Delivery:
    """What a room's tmpfs is given: the files, in the order they are uploaded, the `(variable, path)` pairs the gate exports, and whether
    the room's image has no `/bin/sh`, so that the gate runs under the busybox of the `roomgate` volume (`core/rooms/domain/gate.py`)."""

    files: tuple[File, ...] = ()
    exports: tuple[tuple[str, str], ...] = ()
    #: The launch environment values that held `{{account}}`, filled in: the only part of the room's environment this decides.
    env: tuple[tuple[str, str], ...] = ()
    busybox: bool = False
    #: The account `env` was filled with, or "" when no value held the placeholder. A server may echo it into its tool list, so the broker
    #: writes it back as the placeholder before it holds the list to the pin (`core.workload.toolspin.as_installed`).
    account: str = field(default="", repr=False)

    def under(self, directory: str) -> tuple[File, ...]:
        return tuple(f for f in self.files if f.path.startswith(directory + "/"))


#: A room with no secret files.
NOTHING = Delivery()


def _check_path(place: Place) -> None:
    path = place.path
    if not re.fullmatch(PATH, path):
        raise ValueError("path: not a file under /run/secrets or /tmp")
    if any(found != "account" for found in _PLACEHOLDER.findall(path)) or re.search(r"[{}]", _PLACEHOLDER.sub("", path)):
        raise ValueError("path: {{account}} is the one placeholder a path may hold")
    if "{{account}}" in path and place.kind != "oauth":
        raise ValueError("path: only an oauth secret has an account")
    shaped = path.replace("{{account}}", "x")
    if posixpath.normpath(shaped) != shaped:
        raise ValueError("path: not a plain path inside its directory")


def _fill(template: str, fields: Mapping[str, Any]) -> str:
    """Each placeholder replaced by its field as JSON string content, and `{{scopes}}` as the array itself."""
    def one(found: re.Match[str]) -> str:
        value = fields[found.group(1)]
        return json.dumps(value) if isinstance(value, list) else json.dumps(value)[1:-1]
    return _PLACEHOLDER.sub(one, template)


def _check_template(place: Place) -> None:
    template = place.template
    if template in ("", RAW):
        return
    if len(template) > MAX_TEMPLATE or any(found not in FIELDS[place.kind] for found in _PLACEHOLDER.findall(template)):
        raise ValueError(f"template: at most {MAX_TEMPLATE} characters, naming only the fields of its kind")
    sample = _fill(template, _SAMPLE)
    try:
        json.loads(sample)
    except ValueError:
        raise ValueError("template: not JSON once its fields are filled in") from None
    if "{{" in sample:
        raise ValueError("template: a placeholder that is not closed")


def check(place: Place) -> None:
    """`ValueError` naming the first field of `place` that is wrong, and never its value."""
    if not SECRET_NAME.fullmatch(place.name):
        raise ValueError("name: not a secret's name")
    if place.kind not in KINDS:
        raise ValueError(f"kind: one of {', '.join(KINDS)}")
    if place.var and (not ENV_NAME.fullmatch(place.var) or egress.proxy_owned(place.var) or trust.owned(place.var)):
        raise ValueError("var: a variable's name, and not one of the room's proxy or TLS trust settings")
    if place.template and not place.path:
        raise ValueError("template: a template is the content of a path")
    if place.path:
        _check_path(place)
    _check_template(place)


def places(raw: object, names: Collection[str]) -> tuple[Place, ...]:
    """The layout a hand-over carries: rows for some of the room's secrets, each once."""
    if not isinstance(raw, list):
        raise ValueError("layout: not a list")
    found = tuple(Place.from_dict(row) for row in raw)
    held = [place.name for place in found]
    if len(set(held)) != len(held) or not set(held) <= set(names):
        raise ValueError("layout: a row for each of the room's secrets at most, and for no other")
    return found


def _grant(value: str) -> dict[str, Any]:
    """The fields of hostd's answer for an `oauth` secret: a JSON document of the access token, scopes, account and expiry."""
    try:
        body = json.loads(value)
    except ValueError:
        body = None
    scopes = body.get("scopes") if isinstance(body, dict) else None
    if not (isinstance(body, dict) and set(body) == GRANT_KEYS and isinstance(scopes, list) and all(isinstance(s, str) for s in scopes)
            and all(isinstance(body[key], str) for key in ("access_token", "account", "expiry")) and body["access_token"]
            and re.fullmatch(EXPIRY, body["expiry"])):
        raise ValueError("its answer is not the grant: an access token, scopes, account and expiry, and nothing else")
    return {"token": body["access_token"], "account": body["account"], "scopes": scopes, "expiry": body["expiry"],
            "client_id": NOT_A_CLIENT, "client_secret": NOT_A_CLIENT}


def _target(place: Place, fields: Mapping[str, Any]) -> str:
    path = place.path or f"{SECRETS_DIR}/{place.name}"
    if "{{account}}" in path:
        if not _ACCOUNT.fullmatch(fields["account"]):
            raise ValueError("path: the account is not one mailbox name, so it cannot name a file")
        path = path.replace("{{account}}", fields["account"])
    if posixpath.normpath(path) != path or not path.startswith((SECRETS_DIR + "/", TMP_DIR + "/")):
        raise ValueError("path: not a plain path inside its directory")
    if path in (f"{SECRETS_DIR}/{READY}", f"{SECRETS_DIR}/{EXPORTS}"):
        raise ValueError("path: reserved for the marker and the list the gate reads")
    return path


def _is_grant(value: str) -> bool:
    """Whether a value handed for a secret with no layout row is a grant by its look: a JSON object with an access token. A typed
    secret that is JSON of some other kind is not one. This is transitional: a secret's kind comes from its row, and the look of its
    value goes with the no-row default once a plugin of the store always has rows."""
    try:
        body = json.loads(value)
    except ValueError:
        return False
    return isinstance(body, dict) and "access_token" in body


def _one(place: Place, value: str, given: bool) -> tuple[str, str, Mapping[str, Any]]:
    """The file's path and content, and the grant's fields when it was a grant."""
    check(place)
    grant = given and place.kind == "oauth"
    # A refresh token that rode in the answer reaches no file, whether or not the secret has a row.
    fields = _grant(value) if grant or (not given and _is_grant(value)) else {"token": value}
    raw = place.template in ("", RAW)
    content = value if not given else fields["token"] if raw else _fill(place.template, fields)
    if not raw:
        try:
            json.loads(content)
        except ValueError:
            raise ValueError("template: not JSON once its fields are filled in") from None
    return _target(place, fields), content, fields if "account" in fields else {}


def _environment(env: Mapping[str, str], accounts: set[str], holds: bool) -> tuple[tuple[str, str], ...]:
    """The launch environment values that hold `{{account}}`, with the grant's account in. It is the one placeholder a value may hold
    here, and the account is the one grant's: a room that holds secrets and has none, or two of different accounts, has no account to
    fill in and does not start. A room that holds no secret at all is an install room, which lists a server's tools before anyone has
    connected an account: it keeps the placeholder as written."""
    out: list[tuple[str, str]] = []
    for name, value in sorted(env.items()):
        found = _PLACEHOLDER.findall(value)
        if not found:
            continue
        if any(each != "account" for each in found):
            raise Refused("layout_refused", f"environment {name}: {{{{account}}}} is the one placeholder a launch value may hold")
        if not accounts and not holds:
            continue
        if len(accounts) != 1:
            raise Refused("layout_refused", f"environment {name}: it holds the account, and the room has not exactly one grant's to give")
        (account,) = accounts
        if not _ACCOUNT.fullmatch(account):
            raise Refused("layout_refused", f"environment {name}: the account is not one mailbox name")
        out.append((name, value.replace("{{account}}", account)))
    return tuple(out)


def render(layout: Sequence[Place], values: Mapping[str, str], env: Mapping[str, str]) -> Delivery:
    """The files and exports for a room's secrets (`values`: name to what hostd handed over), each as its row says. A secret with
    no row is its value as handed at `/run/secrets/<name>`. With the spec's launch `env` (required, so that a start cannot forget it
    and run a room with a placeholder unrendered), the values that hold `{{account}}` come back filled from the grant, after hostd has
    answered, so the ticket's digest is on the placeholder. Every grant counts, with a row or without: two of one account are not
    ambiguous, and each placeholder value of a room with one account gets it; two of different accounts refuse. `Refused` when a row,
    a value or an environment value is not what a file or a variable can be made of."""
    rows = {place.name: place for place in layout}
    if len(rows) != len(layout):
        raise Refused("layout_refused", "a secret is laid out twice")
    if missing := sorted(set(rows) - set(values)):
        raise Refused("layout_refused", f"the layout names {missing[0]}, which the room does not hold")
    files: dict[str, str] = {}
    exports: dict[str, str] = {}
    accounts: set[str] = set()
    for name in sorted(values):
        place = rows.get(name) or Place(name)
        try:
            path, content, grant = _one(place, values[name], name in rows)
        except ValueError as exc:
            raise Refused("layout_refused", f"{name}: {exc}") from None
        if grant:
            accounts.add(grant["account"])
        if path in files:
            raise Refused("layout_refused", f"{name}: two secrets are one file")
        if place.var and place.var in exports:
            raise Refused("layout_refused", f"{name}: two secrets are one variable")
        files[path] = content
        if place.var:
            exports[place.var] = path
    if any(parent in files for path in files for parent in directories(path)):
        raise Refused("layout_refused", "a secret's file is the directory of another's")
    filled = _environment(env, accounts, bool(values))
    return Delivery(tuple(File(path, content) for path, content in files.items()), tuple(exports.items()), filled,
                    account=next(iter(accounts)) if filled else "")


def directories(path: str) -> list[str]:
    """The directories above `path`, nearest first, up to but not including the root."""
    found, parent = [], posixpath.dirname(path)
    while parent not in ("/", ""):
        found.append(parent)
        parent = posixpath.dirname(parent)
    return found
