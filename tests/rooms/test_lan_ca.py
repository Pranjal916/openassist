"""A `lan` row may name the CA that issued its host's certificate instead of pinning the leaf (`tls.ca`), for a host whose certificate is renewed too often to pin (Caddy's."""

from __future__ import annotations

import hashlib
import json

import pytest

from core.plugins.domain import installcard
from core.rooms.app.pinned import with_trust
from core.workload import trust
from core.workload.lan import EXAMPLE_CA_PIN, Lan, colon, is_example_ca
from core.workload.layout import Delivery
from core.workload.spec import Refused, parse
from tests.plugins.labfile import PATH as LAB_EXAMPLE
from tests.plugins.test_lan_spec import PVE
from tests.rooms.conftest import derived
from tests.rooms.test_lan_trust import CERT_A, CERT_B, NODE, PINNED, der_of

CA = trust.pem(der_of(CERT_A))
SURE = {"host": "finance.home.arpa", "address": "10.123.0.14", "port": 443, "scheme": "https", "tls": {"ca": CA}}


def test_a_row_names_one_ca_and_keeps_its_fingerprint_and_its_spelling():
    row = Lan.from_dict(SURE)
    assert (row.pin, row.ca) == ("", CA) and row.to_dict() == SURE
    assert row.ca_pin == "sha256:" + hashlib.sha256(der_of(CERT_A)).hexdigest() and Lan.from_dict(row.to_dict()) == row


@pytest.mark.parametrize("tls", [{"ca": CA, "pin": "sha256:" + "a" * 64}, {"ca": "not a certificate"}, {"ca": ""}, {"ca": CA + CA}, {"ca": CA, "extra": 1},
                                 {"ca": CA.replace("CERTIFICATE", "PRIVATE KEY")}, {"ca": 7}, {"ca": "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"}, {}])
def test_a_ca_is_one_pem_certificate_and_nothing_else(tls):
    with pytest.raises(ValueError, match=r"lan\.tls"):
        Lan.from_dict({**SURE, "tls": tls})


def test_a_ca_is_for_an_https_entry_alone():
    with pytest.raises(ValueError, match="https entry alone"):
        Lan.from_dict({"host": "x.home.arpa", "address": "10.123.0.14", "port": 80, "scheme": "http", "tls": {"ca": CA}})


def test_an_https_entry_with_neither_a_pin_nor_a_ca_is_refused():
    with pytest.raises(ValueError, match=r"tls\.pin\) or names the CA"):
        Lan.from_dict({k: v for k, v in SURE.items() if k != "tls"})


def test_a_room_with_only_a_ca_is_given_it_as_its_trust_and_no_probe_runs():
    spec = parse(derived(lan=[SURE]))
    done = with_trust(lambda *_: (_ for _ in ()).throw(AssertionError("a probe ran")), "", spec, Delivery())
    (written,) = [f for f in done.files if f.path == trust.CA_PATH]
    assert written.content == CA and dict(done.env) == dict(trust.env())


def test_a_room_with_a_ca_and_a_pinned_leaf_trusts_both_and_probes_only_the_leaf():
    import base64
    asked = []

    def run(spec, timeout, limit):
        from core.rooms.domain.record import Ran
        asked.append(spec.lan[0].host)
        return Ran(0, base64.b64encode(der_of(CERT_B)), b"")

    other = {**PVE, "tls": {"pin": trust.fingerprint(der_of(CERT_B))}}
    spec = parse(derived(lan=[SURE, other]))
    done = with_trust(run, NODE, spec, Delivery())
    (written,) = [f for f in done.files if f.path == trust.CA_PATH]
    assert asked == [PVE["host"]] and written.content == CA + trust.pem(der_of(CERT_B))
    assert PINNED["tls"]["pin"] != other["tls"]["pin"]


def test_the_card_says_the_hosts_certificate_must_be_issued_by_the_ca_with_this_fingerprint():
    card = {"name": "ledger", "version": "0.1.0", "source": "checked:ledger", "can": [], "cant": [], "tools": [], "lan": [SURE], "spec_digest": "d", "tier": "medium", "tier_reason": "r",
            "inferred": [], "secrets": [], "files": []}
    assert f"the host's certificate must be issued by the CA with this fingerprint: {colon(Lan.from_dict(SURE).ca_pin)}" in installcard.text(card)


def shipped_cas() -> dict[str, str]:
    """The CA each CA row of the example lab file ships, by plugin: the placeholder an owner replaces with their own."""
    rows = json.loads(LAB_EXAMPLE.read_text(encoding="utf-8"))["plugins"]
    return {name: r["tls"]["ca"] for name, entry in rows.items() for r in entry["lan"].values() if "ca" in r.get("tls", {})}


def test_a_room_that_holds_the_example_ca_the_example_lab_file_ships_does_not_start_and_no_probe_runs():
    """The example lab file ships an example CA in each CA row as the placeholder for the owner's own."""
    cas = shipped_cas()
    assert sorted(cas) == ["ledger", "proxmox"]
    for name, ca in cas.items():
        spec = parse(derived(lan=[{**SURE, "tls": {"ca": ca}}]))
        assert spec.lan[0].example_ca and spec.lan[0].ca_pin == EXAMPLE_CA_PIN, name
        with pytest.raises(Refused, match="example CA") as refused:
            with_trust(lambda *_: (_ for _ in ()).throw(AssertionError("a probe ran")), "", spec, Delivery())
        assert refused.value.code == "lan_unpinned", name
    assert not Lan.from_dict(SURE).example_ca


def test_the_example_ca_is_known_by_its_certificate_and_not_by_how_its_pem_is_spelled():
    """One rule, in one place (`lan.is_example_ca`), for the lab file, the room's start and `pins`: the sha256 of the DER, so a PEM wrapped at another width, with CRLF or with space around it is the same CA."""
    example = shipped_cas()["ledger"]
    body = "".join(example.strip().splitlines()[1:-1])
    spellings = ["\n".join(["-----BEGIN CERTIFICATE-----", *(body[i:i + 40] for i in range(0, len(body), 40)), "-----END CERTIFICATE-----"]) + "\n",
                 example.replace("\n", "\r\n"), f"  {example}\n\n", example.strip()]
    assert is_example_ca(example) and all(is_example_ca(spelling) for spelling in spellings)
    assert not any(is_example_ca(other) for other in (CA, "", "not a certificate", None, 7, "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----"))
