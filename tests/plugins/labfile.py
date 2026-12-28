"""The example lab file (`config/lab.example.json`) as the lab the shipped checked list is tested with."""

from __future__ import annotations

import copy
import datetime
import json
import ssl
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from core import lab

PATH = Path(__file__).resolve().parents[2] / "config" / "lab.example.json"


def make_ca(name: str, seed: int | None = None) -> str:
    """A self-signed certificate named `name`, as a PEM: a CA no one else has. With `seed` it is the same bytes every run (a fixed key, dates and serial, and a
    deterministic signature), so a golden file that holds it can be written again byte for byte."""
    key = ec.derive_private_key(seed, ec.SECP256R1()) if seed else ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime(2026, 11, 1, tzinfo=datetime.UTC) if seed else datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key()).serial_number(seed or x509.random_serial_number())
            .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=3650)).sign(key, hashes.SHA256(), ecdsa_deterministic=bool(seed)))
    return ssl.DER_cert_to_PEM_cert(cert.public_bytes(serialization.Encoding.DER))


#: A CA that is not the example one: the owner's own, the same every run.
OWNERS_CA = make_ca("The owner's own CA", seed=20261101)
_RAW = json.loads(PATH.read_text(encoding="utf-8"))
AS_SHIPPED = lab.parse(_RAW)
#: The example CA the list and the example file ship in each CA row.
EXAMPLE_CA = _RAW["plugins"]["ledger"]["lan"]["finance.home.arpa"]["tls"]["ca"]
#: The host the Proxmox row of the shipped list names. A test that must match a shipped row reads the name here rather
#: than writing it down (`deploy/no-identity.py` sweeps tests for it).
HYPERVISOR: str = next(iter(_RAW["plugins"]["proxmox"]["lan"]))


def _owned() -> dict:
    raw = copy.deepcopy(_RAW)
    for body in raw["plugins"].values():
        for row in body["lan"].values():
            if "ca" in row.get("tls", {}):
                row["tls"] = {"ca": OWNERS_CA}
    return raw


EXAMPLE = lab.parse(_owned())
