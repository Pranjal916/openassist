"""A secret's row, in a plugin's block and sealed spec: one parser for both.

A row names a secret, its `kind` (`token`, typed into the vault's mount; `oauth`, minted per start for a `service`
and `scopes`) and its room placement (`path`, `template`, `var`), whose grammar `core.workload.layout` owns. No
value is printed.

An `optional` token is one the plugin starts without: hostd hands it empty until the owner types it, so its template must
still be what the server reads with no value. `label` and `help` are what the install card says of it in place of its
name; a package may not set them (`app/lint.rules`), so a card's words for a password field are the checked list's.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from core.plugins.domain.fields import choice, exact, text, texts
from core.plugins.domain.patterns import LINE
from core.workload.spec import NAME, SECRET_NAME
from core.plugins.domain.launch import variable
from core.workload import layout

__all__ = ["HELP", "LABEL", "SCOPE", "Secret", "SecretKind", "parse", "parse_rows"]

#: A scope, spelled as the consent manifest spells it (`config/connectors/<name>.json`): a URL for Google. The schema's twin is pinned in `tests/contract/test_workload_spec_schema.py`.
SCOPE = r"[A-Za-z0-9][A-Za-z0-9:/._@+-]{0,199}"
#: What a card calls a secret, and the sentence under its field: one line each.
LABEL = rf"{LINE}{{1,80}}"
HELP = rf"{LINE}{{1,300}}"


class SecretKind(StrEnum):
    TOKEN = "token"
    OAUTH = "oauth"


@dataclass(frozen=True)
class Secret:
    """`var` is what the gate exports it as, `path` and `template` a file the server reads; `oauth` names a service and scopes."""

    name: str
    kind: SecretKind
    var: str = ""
    path: str = ""
    template: str = ""
    service: str = ""
    scopes: tuple[str, ...] = ()
    optional: bool = False
    label: str = ""
    help: str = ""

    def place(self) -> layout.Place:
        """The part of the row the room is laid out by; the service and scopes are the card's."""
        return layout.Place(self.name, self.kind.value, self.var, self.path, self.template)

    def to_dict(self) -> dict[str, Any]:
        """The row in the one spelling `parse` reads back to an equal `Secret`."""
        out: dict[str, Any] = {"name": self.name, "kind": self.kind.value}
        out.update({key: value for key in ("var", "path", "template") if (value := getattr(self, key))})
        if self.kind is SecretKind.OAUTH:
            out.update(service=self.service, scopes=list(self.scopes))
        return out | self.shown(optional_only=True)

    def shown(self, *, optional_only: bool = False) -> dict[str, Any]:
        """What a card says of the row, never a value: its name and kind (unless `optional_only`), then `optional`, `label` and `help` when set."""
        said = {} if optional_only else {"name": self.name, "kind": self.kind.value}
        return said | ({"optional": True} if self.optional else {}) | {key: value for key in ("label", "help") if (value := getattr(self, key))}


def parse(raw: object) -> Secret:
    body = exact(raw, ("name", "kind"), "secrets", optional=("var", "path", "template", "service", "scopes", "optional", "label", "help"))
    kind = choice(SecretKind, body["kind"], "secrets.kind")
    if {"service", "scopes"} & set(body) != ({"service", "scopes"} if kind is SecretKind.OAUTH else set()):
        raise ValueError("secrets: an oauth secret names its service and its scopes, and a token names neither")
    if kind is SecretKind.OAUTH and not body["scopes"]:
        raise ValueError("secrets: an oauth secret names at least one scope: a card that shows none is not what a grant is made for")
    if not isinstance(body.get("optional", False), bool) or (body.get("optional") and kind is not SecretKind.TOKEN):
        raise ValueError("secrets.optional: true or false, and only a token may be optional: a sign-in is asked for at install")
    row = Secret(
        text(body["name"], SECRET_NAME.pattern, "secrets.name"), kind, variable(body["var"], "secrets.var") if "var" in body else "",
        text(body["path"], layout.PATH, "secrets.path") if "path" in body else "",
        text(body["template"], rf".{{0,{layout.MAX_TEMPLATE}}}", "secrets.template") if "template" in body else "",
        text(body["service"], NAME, "secrets.service") if "service" in body else "",
        texts(body["scopes"], SCOPE, "secrets.scopes") if "scopes" in body else (), body.get("optional", False) is True,
        text(body["label"], LABEL, "secrets.label") if "label" in body else "", text(body["help"], HELP, "secrets.help") if "help" in body else "")
    try:
        layout.check(row.place())
    except ValueError as exc:
        raise ValueError(f"secrets.{exc}") from None
    return row


def parse_rows(raw: object) -> tuple[Secret, ...]:
    """A list of rows, each name once."""
    if not isinstance(raw, list):
        raise ValueError("secrets: not a list")
    rows = tuple(parse(row) for row in raw)
    if len({row.name for row in rows}) != len(rows):
        raise ValueError("secrets: a name is used twice")
    return rows
