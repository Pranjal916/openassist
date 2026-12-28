"""The vault's proxy list of the owner's model hosts: hosts added past the shipped list, and the copy the proxy reads.

Two owner acts put a host on the proxy, each behind the account password: saving its address on the Models page (`add`;
this process checks the password itself), and approving its `PROVIDER:endpoint` card (`core/security/hoststore`).
`publish` writes only rows where the two agree, so the policy volume alone moves nothing. Removing asks nobody and bites
at once: admission re-reads the card store on every call.

The proxy re-checks every row (`gateway/cmd/proxylist`, `contracts/proxy-hosts.vectors.json`), resolves names and
restarts smokescreen when the copy changes, cutting calls in flight. No route here opens to a turn.

The truth is `proxy-hosts.json` beside the vault; the copy is `owner-hosts.json` on the `proxylist` volume, written only
by the vault. With `OPENASSIST_PROXY_LIST_DIR` unset there is no copy.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from core.security import hoststore as hoststore_mod
from core.security import vault as vault_mod
from core.util.atomic import atomic_write_bytes

__all__ = ["LIST_ENV", "LIST_NAME", "SETTLE_S", "Refused", "check", "check_row", "copy_path", "rows", "add", "remove", "published", "reconcile"]

SCHEMA_VERSION = 1
LIST_ENV = "OPENASSIST_PROXY_LIST_DIR"
LIST_NAME = "owner-hosts.json"
#: How long a call waits after this process changed the copy: the proxy reads it every half second and restarts in well under one.
SETTLE_S = 2.0
#: The host machine as a container names it: private by definition, and the proxy resolves it from its own `extra_hosts`.
MACHINE = "host.docker.internal"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
#: WHAT "PRIVATE" MEANS HERE: the three RFC 1918 ranges and carrier-grade NAT (a tailnet's addresses), as Go's `IsPrivate` plus that range in the
#: launcher. Not `ipaddress.is_private`, which also counts the documentation ranges and would let plain http reach a public-looking address.
_PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))
_LOCK = threading.Lock()


class Refused(ValueError):
    """A URL the vault's proxy will not take, with the sentence that says why and what to type instead. `code` is the vectors' `why`."""

    def __init__(self, code: str, sentence: str):
        super().__init__(sentence)
        self.code = code


def check_row(scheme: str, host: str, port: int) -> None:
    """Raise `Refused` for a row the proxy must never carry; the launcher refuses the same rows (`contracts/proxy-hosts.vectors.json`)."""
    if scheme not in ("http", "https") or not (0 < port < 65536):
        raise Refused("scheme", "A model endpoint is an http or https URL with a port from 1 to 65535.")
    if "*" in host:
        raise Refused("wildcard", "A wildcard cannot be allowed: type the one host the model server answers at.")
    if ":" in host:
        raise Refused("ipv6", "An IPv6 address cannot be allowed yet: type the server's name or its IPv4 address.")
    if host == "localhost" or host.endswith(".localhost"):
        raise Refused("loopback", f"{host} is the vault's own container, not your computer: type {MACHINE} for a server on this machine.")
    if _IPV4.fullmatch(host):
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            raise Refused("name", f"{host} is not an IPv4 address.") from None
        if ip.is_loopback:
            raise Refused("loopback", f"{host} is the vault's own container, not your computer: type {MACHINE} for a server on this machine.")
        if ip.is_link_local:
            raise Refused("link-local", f"{host} is a link-local address (a cloud's metadata service lives there): no model server is allowed there.")
        if ip.is_multicast or ip.is_unspecified or ip.is_reserved or ip == ipaddress.IPv4Address("255.255.255.255"):
            raise Refused("special", f"{host} is not an address a model server answers at.")
        if scheme == "http" and not any(ip in n for n in _PRIVATE):
            raise Refused("plain-http", f"Plain http to {host} would send your key across the internet unencrypted: use https.")
        return
    if not _NAME.fullmatch(host):
        raise Refused("name", f"{host!r} is not a host name the proxy can match: type it in lowercase letters, digits, dots and dashes "
                              "(a name in another script in its xn-- form).")


def check(url: str) -> dict:
    """`{scheme, host, port, url}` for a URL the vault's proxy may carry, or raise `Refused`."""
    try:
        normal = hoststore_mod.normalise_base_url(url)
    except ValueError as exc:
        raise Refused("url", str(exc)) from None
    parts = urlsplit(normal)
    host = (parts.hostname or "").lower()
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise Refused("scheme", "A model endpoint is an http or https URL with a port from 1 to 65535.") from None
    check_row(parts.scheme, host, port)
    return {"scheme": parts.scheme, "host": host, "port": port, "url": normal}


def _truth() -> Path:
    return vault_mod.vault_root().parent / "proxy-hosts.json"


def copy_path() -> Path | None:
    where = os.environ.get(LIST_ENV, "").strip()
    return Path(where) / LIST_NAME if where else None


def rows() -> list[dict]:
    """The hosts the owner typed with the password, one per provider. A record that does not read is no rows, said by the caller's 503."""
    try:
        data = json.loads(_truth().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return [r for r in data.get("hosts") or [] if isinstance(r, dict) and isinstance(r.get("slug"), str)]


def _write_truth(held: list[dict]) -> None:
    atomic_write_bytes(_truth(), (json.dumps({
        "schema_version": SCHEMA_VERSION,
        "_": "Model hosts the owner typed with the account password (hostd/proxylist.py). The proxy carries a row once its card is approved.",
        "hosts": held}, indent=2, sort_keys=True) + "\n").encode())


def add(slug: str, url: str) -> dict:
    """Record the host of `url` for `slug`, replacing that provider's row, and publish. The caller has checked the password."""
    row = {**check(url), "slug": slug, "at_ms": int(time.time() * 1000)}
    with _LOCK:
        _write_truth([*[r for r in rows() if r.get("slug") != slug], row])
    reconcile()
    return row


def remove(slug: str) -> bool:
    """Forget the provider's row and publish. True when one went."""
    with _LOCK:
        held = rows()
        kept = [r for r in held if r.get("slug") != slug]
        if len(kept) != len(held):
            _write_truth(kept)
    reconcile()
    return len(kept) != len(held)


def published() -> list[dict]:
    """The rows whose URL is the one the provider's approved card granted: what the proxy carries."""
    granted = {r.get("slug"): r.get("base_url") for r in hoststore_mod.endpoints()}
    return [{"slug": r["slug"], "scheme": r["scheme"], "host": r["host"], "port": r["port"]}
            for r in rows() if r.get("url") and granted.get(r["slug"]) == r.get("url")]


def reconcile() -> bool:
    """Write the proxy's copy when it differs from what `published` says now. True when it was written, so a caller may wait `SETTLE_S`."""
    target = copy_path()
    if target is None:
        return False
    body = (json.dumps({"schema_version": SCHEMA_VERSION, "hosts": sorted(published(), key=lambda r: (r["slug"], r["host"]))},
                       indent=2, sort_keys=True) + "\n").encode()
    with _LOCK:
        try:
            if target.read_bytes() == body:
                return False
        except FileNotFoundError:
            pass
        atomic_write_bytes(target, body)
    return True
