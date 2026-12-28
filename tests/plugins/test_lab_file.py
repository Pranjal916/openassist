"""The owner's lab file (`core/lab.py`): the checked list ships placeholder addresses and host names."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from core import lab
from core.plugins.adapters import checked
from core.plugins.app import install, pages
from core.plugins.ports import StoreError
from tests.plugins.labfile import EXAMPLE_CA
from core.spaces.adapters import templates
from tests.plugins import widgets
from tests.plugins.catalog import lay

REPO = Path(__file__).resolve().parents[2]
LAN = {"host": "node1.home.arpa", "address": "10.255.255.1", "port": 22, "scheme": "ssh"}


def entry(**server) -> dict:
    row = copy.deepcopy(widgets.entry_dict())
    (body,) = row["block"]["servers"].values()
    body.update(server)
    return row


def written(tmp_path: Path, *rows: dict) -> Path:
    path = lay(tmp_path / "checked", *rows)
    return path


LAB = lab.parse({"version": 1, "plugins": {"widgets": {"lan": {"node1.home.arpa": {"address": "10.123.0.31", "port": 22, "user": "root"}}}}, "links": {"ledger": "https://10.123.0.14"}})
ZEROS = {"pin": "sha256:" + "0" * 64}
HTTPS = {**LAN, "scheme": "https", "port": 8006, "tls": ZEROS}
CA = EXAMPLE_CA


def rewrapped(pem: str, width: int, newline: str = "\n") -> str:
    """The same certificate in another spelling: its base64 cut at `width` columns, with `newline` between lines."""
    body = "".join(pem.strip().splitlines()[1:-1])
    return newline.join(["-----BEGIN CERTIFICATE-----", *(body[i:i + width] for i in range(0, len(body), width)), "-----END CERTIFICATE-----"]) + newline


OWN_CA = "-----BEGIN CERTIFICATE-----\n" + "B" * 64 + "\n-----END CERTIFICATE-----\n"


def given(**row) -> lab.Lab:
    return lab.parse({"version": 1, "plugins": {"widgets": {"lan": {"node1.home.arpa": {"address": "10.123.0.31", **row}}}}})


def test_a_placeholder_row_gets_the_owners_address_and_the_tls_of_the_kind_it_ships_and_not_their_login():
    merged, setup = lab.apply(entry(lan=[LAN]), LAB)
    (server,) = merged["block"]["servers"].values()
    assert server["lan"] == [{**LAN, "address": "10.123.0.31"}] and setup == ""
    new = {"pin": "sha256:" + "a" * 64}
    assert lab.apply(entry(lan=[HTTPS]), given(tls=new))[0]["block"]["servers"]["widgets"]["lan"][0]["tls"] == new
    ca = {"ca": OWN_CA}
    assert lab.apply(entry(lan=[{**HTTPS, "tls": {"ca": CA}}]), given(tls=ca))[0]["block"]["servers"]["widgets"]["lan"][0]["tls"] == ca
    assert lab.apply(entry(lan=[HTTPS]), given(port=8006))[0]["block"]["servers"]["widgets"]["lan"][0]["port"] == 8006


@pytest.mark.parametrize("shipped, row, field", [
    (LAN, {"port": 2222}, "port"), (HTTPS, {"port": 443}, "port"),
    (HTTPS, {"tls": {"ca": CA}}, "pin"), ({**HTTPS, "tls": {"ca": CA}}, {"tls": ZEROS}, "ca"),
    (LAN, {"tls": ZEROS}, "no certificate"), ({k: v for k, v in HTTPS.items() if k != "tls"} | {"scheme": "http"}, {"tls": ZEROS}, "no certificate")])
def test_the_file_cannot_move_a_shipped_port_swap_a_pin_for_a_ca_or_give_a_row_a_tls_it_did_not_ship(shipped, row, field, tmp_path):
    owner = given(**row)
    with pytest.raises(ValueError, match=field) as raised:
        lab.apply(entry(lan=[shipped]), owner)
    assert "10.123.0.31" not in str(raised.value) and "2222" not in str(raised.value)
    listed = checked.load(written(tmp_path, entry(lan=[shipped])), lab=owner)["widgets"]
    assert listed.setup.startswith("Needs setup: your lab file's row for widgets is not right") and listed.entry.block.servers[0].lan == ()
    assert "10.123.0.31" not in listed.setup


@pytest.mark.parametrize("owner", [given(), given(tls={"ca": CA}), given(tls={"ca": CA.strip()}), given(tls={"ca": rewrapped(CA, 40)}), given(tls={"ca": rewrapped(CA, 76, "\r\n")})],
                         ids=["only an address", "the shipped CA", "without its last newline", "re-wrapped at 40 columns", "re-wrapped at 76 with CRLF"])
def test_a_row_that_ships_a_ca_is_not_set_up_by_an_address_or_by_that_same_ca_and_the_plugin_needs_setup(owner, tmp_path):
    """The CA a list ships is a placeholder: it stands for the CA nobody but the owner has."""
    shipped = {**HTTPS, "tls": {"ca": CA}}
    merged, setup = lab.apply(entry(lan=[shipped]), owner)
    assert "lan" not in merged["block"]["servers"]["widgets"] and setup == "Needs setup: add the CA that issued node1's certificate to your lab file."
    listed = checked.load(written(tmp_path, entry(lan=[shipped])), lab=owner)["widgets"]
    assert listed.setup == setup and listed.entry.block.servers[0].lan == ()


def test_a_plugin_keeps_the_rows_whose_ca_the_owner_gave_and_drops_the_one_that_still_holds_the_shipped_one():
    shipped = {**HTTPS, "tls": {"ca": CA}}
    other = {**shipped, "host": "apps.home.arpa", "address": "10.255.255.2"}
    merged, setup = lab.apply(entry(lan=[shipped, other]), given(tls={"ca": OWN_CA}))
    assert [r["host"] for r in merged["block"]["servers"]["widgets"]["lan"]] == ["node1.home.arpa"] and setup == ""


def test_a_placeholder_row_the_file_does_not_name_is_dropped_and_a_plugin_left_with_none_needs_setup():
    other = {**LAN, "host": "apps.home.arpa", "address": "10.255.255.2"}
    merged, setup = lab.apply(entry(lan=[LAN, other]), LAB)
    assert [r["host"] for r in merged["block"]["servers"]["widgets"]["lan"]] == ["node1.home.arpa"] and setup == ""
    merged, setup = lab.apply(entry(lan=[other]), LAB)
    assert "lan" not in merged["block"]["servers"]["widgets"] and setup == "Needs setup: add your address for apps to your lab file."
    assert lab.apply(entry(lan=[LAN]), lab.EMPTY)[1].startswith("Needs setup")


def test_a_row_with_a_real_address_and_an_entry_with_no_lan_are_left_as_they_are():
    real = {**LAN, "address": "10.123.0.9"}
    assert lab.apply(entry(lan=[real]), lab.EMPTY) == (entry(lan=[real]), "")
    assert lab.apply(entry(), lab.EMPTY) == (entry(), "")


@pytest.mark.parametrize("raw", [[], {"version": 2}, {"version": 1, "x": 1}, {"version": 1, "plugins": []}, {"version": 1, "plugins": {"a": {"lan": {"h": {}}}}},
                                 {"version": 1, "plugins": {"a": {"lan": {"h": {"address": "1.1.1.1", "extra": 1}}}}}, {"version": 1, "plugins": {"a": {"lan": {"h": {"address": "x", "port": 0}}}}},
                                 {"version": 1, "plugins": {"a": {"lan": {"h": {"address": "x", "user": "Root!"}}}}}, {"version": 1, "plugins": {"a": {"nope": 1}}},
                                 {"version": 1, "links": {"Ledger": "x"}}])
def test_a_lab_file_that_is_not_closed_and_exact_is_refused(raw):
    with pytest.raises(ValueError, match="lab file"):
        lab.parse(raw)


def test_the_entry_digest_is_the_same_with_the_file_without_it_and_with_another(tmp_path):
    path = written(tmp_path, entry(lan=[LAN]))
    digests = {checked.load(path, lab=owner)["widgets"].source_digest for owner in (LAB, lab.EMPTY)}
    assert len(digests) == 1 and checked.load(path, lab=LAB)["widgets"].raw == checked.load(path, lab=lab.EMPTY)["widgets"].raw


def test_a_plugin_the_file_does_not_name_is_listed_as_needing_setup_in_words_and_cannot_be_installed(tmp_path):
    path = written(tmp_path, entry(lan=[LAN]))
    needs = checked.load(path, lab=lab.EMPTY)
    assert needs["widgets"].setup.startswith("Needs setup") and needs["widgets"].entry.block.servers[0].lan == ()
    row = pages.checked_row("widgets", needs["widgets"], installed=False)
    assert row["blurb"].startswith("Needs setup: add your address for node1")
    with pytest.raises(install.InstallError, match="Needs setup"):
        install.resolve("checked:widgets", needs)
    ready = checked.load(path, lab=LAB)
    assert ready["widgets"].setup == "" and install.resolve("checked:widgets", ready) is ready["widgets"]
    assert ready["widgets"].entry.block.servers[0].lan[0].address == "10.123.0.31"


def test_a_row_of_the_file_that_makes_no_entry_leaves_that_plugin_needing_setup_and_the_list_readable(tmp_path):
    path = written(tmp_path, entry(lan=[LAN]), widgets.entry_dict("gadgets"))
    public = lab.parse({"version": 1, "plugins": {"widgets": {"lan": {"node1.home.arpa": {"address": "8.8.8.8"}}}}})
    listed = checked.load(path, lab=public)
    assert listed["widgets"].setup.startswith("Needs setup: your lab file's row for widgets is not right") and "8.8.8.8" not in listed["widgets"].setup
    assert listed["gadgets"].setup == ""


def test_the_file_the_environment_names_is_read_and_none_named_is_an_empty_lab(tmp_path):
    path = tmp_path / "lab.json"
    path.write_text(json.dumps({"version": 1, "links": {"ledger": "https://10.123.0.14"}}), encoding="utf-8")
    assert lab.read({lab.ENV: str(path)}).links == {"ledger": "https://10.123.0.14"} and lab.read({}) == lab.EMPTY
    for bad in (tmp_path / "missing.json", tmp_path):
        with pytest.raises(ValueError, match="cannot be read"):
            lab.read({lab.ENV: str(bad)})
    path.write_text("{torn")
    with pytest.raises(ValueError, match="not JSON"):
        lab.read({lab.ENV: str(path)})


def test_a_lab_file_that_is_named_and_broken_makes_the_checked_list_unreadable_and_never_an_empty_one(tmp_path, monkeypatch):
    monkeypatch.setenv(lab.ENV, str(tmp_path / "missing.json"))
    with pytest.raises(StoreError, match="lab file"):
        checked.load(written(tmp_path, widgets.entry_dict()))


def test_a_template_opens_a_linked_app_where_the_file_says_and_ships_a_name_for_it(tmp_path):
    raw = {"id": "linked", "name": "Linked", "icon": "chart", "blurb": "A linked app.", "widgets": "An app", "picks": [], "order": 7,
           "reads": {"label": "App", "value": "Its card"},
           "space": {"name": "linked", "title": "Linked", "icon": "chart", "memory": {"area": "linked"},
                     "blocks": [{"id": "wiki", "title": "Wiki", "app": {"name": "Wiki", "open": "https://wiki.home.arpa", "says": "Opens in a new tab."}}]}}
    (tmp_path / "linked.json").write_text(json.dumps(raw), encoding="utf-8")
    assert next(b.app.open for b in templates.load(tmp_path, lab=lab.EMPTY)["linked"].space.blocks if b.app) == "https://wiki.home.arpa"
    got = templates.load(tmp_path, lab=lab.parse({"version": 1, "links": {"wiki": "https://10.123.0.14"}}))["linked"]
    assert next(b.app.open for b in got.space.blocks if b.app) == "https://10.123.0.14"


#: An address of a private network that is not one the product ships as a placeholder or an example. `10.123.0.0/24` is the range `config/lab.example.json` and the gateway's testdata use as stand-ins.
PRIVATE = re.compile(r"\b(?:192\.168\.(?!50\.)\d+\.\d+|10\.(?!255\.255\.|123\.0\.)\d+\.\d+\.\d+|172\.(?:1[6-9]|2\d|3[01])\.\d+\.\d+)\b")


def test_nothing_the_product_ships_of_the_lab_holds_a_private_address_of_the_owners():
    shipped = [*(REPO / "config").rglob("*.json")]
    found = {str(p.relative_to(REPO)): PRIVATE.findall(p.read_text(encoding="utf-8")) for p in shipped if p.is_file() and p.suffix in {".json", ".py", ".md", ".toml"}}
    assert {k: v for k, v in found.items() if v} == {}
