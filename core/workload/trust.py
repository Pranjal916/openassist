"""The one certificate a room trusts for a host of the owner's own network (HL0, D8), and the TLS settings no plugin may name.

A `lan` entry over `https` pins the sha256 of the leaf certificate its host must present (`lan.py` refuses one that does not). The host's certificate is usually self-signed
(Home Assistant's), so no public CA signs it and a client left to itself would refuse it; the answer is never to switch verification off but to make that one
certificate the room's trust. A host whose certificate a private CA issued (Proxmox's, from its cluster CA) is pinned by that CA instead (`ca`): a runtime such as Node refuses one issued leaf as the whole of its trust. At every start the broker reads what the host presents with a one-shot room of its own (`core/rooms/domain/probe.py`), refuses the start
unless it hashes to the pin, and hands the room exactly that certificate as a file and as the trust variables the common runtimes read. A certificate
that changed is a different host as far as the owner's tap goes: the start is refused until a new card pins the new one.

A plugin's own spec, launch (its environment and its flags) and secret layout may not name any of the known trust stores or switches for verification
(`owned`, `flag`: by shape, so `IGNORE_SSL_ERRORS` is caught as well as `NODE_TLS_REJECT_UNAUTHORIZED`): the broker sets the former for the room that pins a certificate and nothing
sets the latter. That is a list, not a wall: a plugin's code can switch verification off whatever its spec says, which is why the room trusts one certificate and the start reads
what the host presents.
"""

from __future__ import annotations

import base64
import re
from core.util.fingerprint import sha256_hex

__all__ = ["CA_PATH", "env", "fingerprint", "flag", "owned", "pem"]

#: Where the pinned certificate is in the room: a 0400 file of the room's uid on its secrets tmpfs, delivered before the server starts.
CA_PATH = "/run/secrets/openassist-lan-ca.pem"
#: The runtimes' own spellings of "trust this file": OpenSSL clients (Python, curl, Go) read `SSL_CERT_FILE` as their store, Node adds `NODE_EXTRA_CA_CERTS`.
_TRUST_FILES = ("SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS")
_STORES = frozenset({"SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH",
                     "AWS_CA_BUNDLE", "PIP_CERT"})
#: The names of a trust store by shape: `*_CA_BUNDLE`, `*_CA_FILE`, `CACERT`, `CAINFO`, `SSL_CERT_DIR` and their flags (`--cacert`, `--ca-file`).
_STORE = re.compile(r"(?:^|_)(?:CA_(?:BUNDLE|FILE|PATH|DIR|CERTS?)|CACERT|CAINFO|CAPATH|CAFILE|SSL_CERT_(?:FILE|DIR)|EXTRA_CA_CERTS)(?:$|_)")
#: The switches that turn certificate or host verification off or down, by the shape their names take. A name is read as `_`-separated words (camelCase split, dashes as underscores), and a
#: word that is only ever a switch is enough: INSECURE, SELF_SIGNED, TRUST_ALL, UNSAFE_TLS, REJECT_UNAUTHORIZED. Otherwise it takes a verb of leave-it-out (NO, SKIP, IGNORE, DISABLE, OFF,
#: BYPASS, ALLOW, ACCEPT) directly before TLS, SSL, a certificate or VERIFY (`IGNORE_SSL_ERRORS`, `ACCEPT_INVALID_CERTS`, `DISABLE_TLS`, `NO_VERIFY`) or before a CHECK of a certificate, SSL, TLS
#: or the hostname (`NO_CHECK_CERTIFICATE`); or it names a verification beside TLS, SSL, a certificate, a peer, HTTPS or a host in either order (`SSL_VERIFY`, `VERIFY_PEER`); or it is the
#: hostname check itself (`CHECK_HOSTNAME`). What it leaves alone is what an ordinary name says: ALLOW_HTTPS, NO_HTTPS, CHECK_HOST, HOST_CHECK_INTERVAL, DISABLE_CERTBOT, TLS_CHECK, ALLOW_CERTAIN_TOOLS,
#: SKIP_VERIFICATION. A list, not a wall: a plugin's own code can switch verification off whatever its spec says, which is why the room trusts one certificate and `core/rooms/app/pinned.py` reads what
#: the host presents.
_CERT = r"CERTS?|CERTIFICATES?"
_SWITCH = re.compile(
    r"(?:^|_)(?:INSECURE|SELF_?SIGNED|TRUST_?ALL|UNSAFE_?(?:TLS|SSL|" + _CERT + r")|REJECT_?UNAUTHORI[SZ]ED|PYTHONHTTPSVERIFY"
    r"|(?:NO|SKIP|IGNORE|DISABLE[D]?|OFF|BYPASS|ALLOW|ACCEPT)_?(?:ALL_?|INVALID_?|UNTRUSTED_?|BAD_?)?(?:TLS|SSL|VERIFY|" + _CERT + r")"
    r"|(?:NO|SKIP|IGNORE|DISABLE[D]?|OFF|BYPASS)_?CHECK_?(?:TLS|SSL|HOSTNAME|" + _CERT + r")"
    r"|(?:TLS|SSL|HTTPS|PEER|HOST(?:NAME)?|" + _CERT + r")_?VERIF[A-Z]*"
    r"|VERIF[A-Z]*_?(?:TLS|SSL|HTTPS|PEER|HOST(?:NAME)?|" + _CERT + r")"
    r"|CHECK_?HOSTNAME)(?:$|_)")
#: A flag's value that says the check is off, for `--verify=false`.
_OFF = frozenset({"false", "0", "no", "off", "none"})
_VERIFYING = re.compile(r"(?:^|_)VERIF[A-Z]*(?:$|_)")


def _shape(word: str) -> str:
    """`skipTLSVerify` and `skip-tls-verify` and `SKIP_TLS_VERIFY` are one name."""
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", word)
    return split.upper().replace("-", "_")


def owned(name: str) -> bool:
    """Whether `name` is a variable a plugin may not set: a trust store, or a switch that turns certificate or host verification off or down."""
    shaped = _shape(name)
    return shaped in _STORES or bool(_STORE.search(shaped) or _SWITCH.search(shaped))


def flag(argument: str) -> bool:
    """Whether a launch argument is a flag that names a trust store or turns verification off (`--insecure`, `-k`, `--no-check-certificate`, `--cacert=/x`, `--verify=false`): its name, past the
    dashes and before any `=`, held to the same shapes as a variable's, and a verification flag given a value that says off. Not an argument that is no flag (a path, a URL, a value)."""
    if argument == "-k":
        return True                 # curl's --insecure; in a plugin's launch nothing else is worth the exception
    if not argument.startswith("-"):
        return False
    name, _, value = argument.lstrip("-").partition("=")
    return owned(name) or (value.lower() in _OFF and bool(_VERIFYING.search(_shape(name))))


def env() -> tuple[tuple[str, str], ...]:
    """What a room that pins a certificate is told to trust: the file, by the variables the common runtimes read."""
    return tuple((name, CA_PATH) for name in _TRUST_FILES)


def fingerprint(der: bytes) -> str:
    """The pin form of a certificate: `sha256:` and the hex of its DER."""
    return "sha256:" + sha256_hex(der)


def pem(der: bytes) -> str:
    """The certificate as PEM, 64 columns to a line."""
    body = base64.b64encode(der).decode()
    return "-----BEGIN CERTIFICATE-----\n" + "".join(body[i:i + 64] + "\n" for i in range(0, len(body), 64)) + "-----END CERTIFICATE-----\n"
