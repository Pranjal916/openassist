"""The owner's lab file: where their own network is, kept out of everything the product ships.

A checked plugin that reaches the owner's network ships its host names, ports and schemes (`config/plugins/checked/`) and an address that is a placeholder
(`10.255.255.x`; a row with any other address is the list's own and is left as it is); the addresses are the owner's, in one JSON file that `OPENASSIST_LAB_FILE` names (`config/lab.example.json` shows it) and no tree of this
repository holds. A row of a plugin the file does not list is dropped, and so is a row that ships a CA and still holds it (the shipped CA is an example that trusts nothing): a plugin left with none *needs setup*: it is shown, in words, and cannot be installed
until the file names it. The file only supplies what the install card then shows, exact and for the owner's own tap (HL0): it widens nothing by being there. It supplies an address and, for a row that ships
a certificate to check, that row's `tls` in the same kind (a pin for a pin, a CA for a CA); it cannot move a shipped port, swap a pin for a CA or give a row a `tls` it did not ship.

`parse` is closed. `apply` gives a shipped entry the owner's addresses without touching what the entry's digest covers (the caller hashes the entry as shipped), so
a process that has no lab file computes the same source digest as the one that has.
"""

from __future__ import annotations

import copy
import ipaddress
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.workload import lan

__all__ = ["ENV", "EMPTY", "Lab", "PLACEHOLDERS", "apply", "parse", "read"]

ENV = "OPENASSIST_LAB_FILE"
#: The addresses a shipped row has until the owner's file gives the real one.
PLACEHOLDERS = ipaddress.ip_network("10.255.255.0/24")
_HOST = r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?"
_ROW_KEYS = {"address", "port", "user", "tls"}
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
MAX_BYTES = 64 * 1024


@dataclass(frozen=True)
class Lab:
    #: plugin name -> lan host -> the owner's row: `address`, and `user` (an SSH login) and `tls` (a pin or a CA) when given. A `port` is read so that an old file parses, and is
    #: refused by `apply` unless it is the one the row ships.
    rows: Mapping[str, Mapping[str, Mapping[str, Any]]] = field(default_factory=dict)
    #: block id -> where a linked app's button opens.
    links: Mapping[str, str] = field(default_factory=dict)


EMPTY = Lab()


def _no(where: str, why: str) -> ValueError:
    return ValueError(f"lab file: {where}: {why}")


def _row(plugin: str, host: str, raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict) or "address" not in raw or raw.keys() - _ROW_KEYS or not re.fullmatch(_HOST, host):
        raise _no(f"{plugin}", "each host is a name with an address, and a port, user or tls if any")
    if not isinstance(raw["address"], str) or ("port" in raw and (type(raw["port"]) is not int or not 1 <= raw["port"] <= 65535)):
        raise _no(f"{plugin}", "an address is text and a port a number")
    if "user" in raw and not (isinstance(raw["user"], str) and _USER.fullmatch(raw["user"])):
        raise _no(f"{plugin}", "a user is a login name")
    if "tls" in raw and not isinstance(raw["tls"], dict):
        raise _no(f"{plugin}", "tls is an object")
    return dict(raw)


def parse(raw: object) -> Lab:
    """`ValueError` naming the field and never a value."""
    if not isinstance(raw, dict) or raw.keys() - {"version", "note", "plugins", "links"} or raw.get("version") != 1:
        raise _no("the file", "version 1, and plugins and links")
    plugins, links = raw.get("plugins", {}), raw.get("links", {})
    if not isinstance(plugins, dict) or not isinstance(links, dict):
        raise _no("plugins and links", "objects")
    rows: dict[str, dict[str, dict[str, Any]]] = {}
    for name, body in plugins.items():
        if not isinstance(body, dict) or body.keys() != {"lan"} or not isinstance(body["lan"], dict):
            raise _no(str(name)[:40], "a plugin is an object of lan")
        rows[name] = {host: _row(name, host, row) for host, row in body["lan"].items()}
    if not all(isinstance(k, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", k) and isinstance(v, str) for k, v in links.items()):
        raise _no("links", "a block id and where it opens")
    return Lab(rows, dict(links))


def read(env: Mapping[str, str] | None = None) -> Lab:
    """The file `OPENASSIST_LAB_FILE` names, or an empty lab when it names none. A file that is named and cannot be read or is not whole is `ValueError`: the owner
    set it, so a silent empty lab would be a plugin that needs setup for a reason they could not see."""
    where = (env if env is not None else os.environ).get(ENV, "")
    if not where:
        return EMPTY
    try:
        data = Path(where).read_bytes()
        if len(data) > MAX_BYTES:
            raise _no("the file", f"over {MAX_BYTES} bytes")
        return parse(json.loads(data))
    except OSError:
        raise _no("the file", "cannot be read") from None
    except json.JSONDecodeError:
        raise _no("the file", "is not JSON") from None


def _placeholder(address: object) -> bool:
    try:
        return ipaddress.ip_address(str(address)) in PLACEHOLDERS
    except ValueError:
        return False


def _supplied(shipped: Mapping[str, Any], mine: Mapping[str, Any]) -> dict[str, Any]:
    """The shipped row with the owner's address and nothing else of the owner's: a port is the list's own, and `tls` is taken only in the kind (`pin` or `ca`) the shipped row
    declares. A refusal names the field and never a value."""
    host = shipped["host"]
    if "port" in mine and mine["port"] != shipped["port"]:
        raise ValueError(f"{host}: the port is the checked list's, which your file cannot move")
    row = {**shipped, "address": mine["address"]}
    if "tls" in mine:
        kind = next(iter(shipped.get("tls", {})), None)
        if kind is None:
            raise ValueError(f"{host}: the checked list ships no certificate to check for this row, so your file gives none")
        if set(mine["tls"]) != {kind}:
            raise ValueError(f"{host}: the checked list ships a {kind} for this row, and your file may give a {kind} and no other kind")
        row["tls"] = mine["tls"]
    return row


def _example_ca(supplied: Mapping[str, Any]) -> bool:
    """Whether a row holds the example CA the list ships in place of the owner's, which trusts nothing (`lan.is_example_ca`, the one rule)."""
    return lan.is_example_ca((supplied.get("tls") or {}).get("ca"))


def apply(entry: Mapping[str, Any], lab: Lab) -> tuple[dict[str, Any], str]:
    """The shipped `entry` with the owner's address (and, in the kind the row ships, its tls) for each placeholder `lan` row the lab names, a placeholder row it does not name dropped, and when that
    leaves a plugin that had placeholder rows with no row at all, the sentence that says it needs setup. A row with a real address, and an entry with no `lan`, are as they are.
    `ValueError` for a row of the file that moves what the list fixes (`_supplied`)."""
    out = copy.deepcopy(dict(entry))
    given = lab.rows.get(str(entry.get("name")), {})
    first, kept_any = "", False
    for server in out["block"]["servers"].values():
        shipped = server.get("lan", [])
        if not any(_placeholder(row["address"]) for row in shipped):
            kept_any = kept_any or bool(shipped)
            continue
        first = first or next(row["host"] for row in shipped if _placeholder(row["address"]))
        kept = []
        for row in shipped:
            if not _placeholder(row["address"]):
                kept.append(row)
            elif (mine := given.get(row["host"])) is not None and not _example_ca(done := _supplied(row, mine)):
                kept.append(done)
        server["lan"] = kept
        kept_any = kept_any or bool(kept)
        if not kept:
            del server["lan"]
    if first and not kept_any:
        short = first.split(".")[0]
        return out, f"Needs setup: add the CA that issued {short}'s certificate to your lab file." if first in given else f"Needs setup: add your address for {short} to your lab file."
    return out, ""
