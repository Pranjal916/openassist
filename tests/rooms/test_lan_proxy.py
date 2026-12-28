"""The LAN exception (`docs/specs/plugins.md`): a `lan` entry is allowed in its own room's proxy and nowhere else."""

from __future__ import annotations

import io
import ipaddress
import json
import tarfile
from dataclasses import replace

import pytest
import yaml

from core.rooms.adapters import proxyfiles
from core.rooms.adapters.recipe import proxy_arguments
from core.workload import egress, lan
from core.workload.lan import Lan
from core.rooms.domain.policy import Policy
from core.workload.spec import Refused, RoomSpec, RoomSpecError, parse
from tests.rooms.conftest import derived, start

ROOM = "0000000000000001"
#: The entries are spoken to over http here: what these walls are about is where an address is allowed, and an https entry's certificate is `test_lan_trust.py`'s.
PVE = {"host": "node1.home.arpa", "address": "10.123.0.10", "port": 8006, "scheme": "http"}
HA = {"host": "ha.local", "address": "fd00::7", "port": 8123, "scheme": "http"}
PVE_ENTRY, HA_ENTRY = Lan.from_dict(PVE), Lan.from_dict(HA)


def files(archive: bytes) -> dict[str, str]:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return {m.name: tar.extractfile(m).read().decode() for m in tar.getmembers() if m.isfile()}  # type: ignore[union-attr]


def proxy_of(fake_docker, room: str):
    return fake_docker.live[f"oa-room-{room}-proxy"]


def test_a_config_with_no_entry_is_the_config_every_room_had():
    assert egress.config() == egress.config(()) and "allow_addresses" not in json.loads(egress.config())
    assert egress.acl(["b.example.org", "a.example.org"]) == egress.acl(["a.example.org", "b.example.org"], ())


def test_an_entry_is_one_address_and_one_port_in_smokescreens_own_key_and_never_a_range():
    rendered = json.loads(egress.config((PVE_ENTRY, HA_ENTRY)))
    assert rendered["allow_addresses"] == ["10.123.0.10:8006", "[fd00::7]:8123"]
    assert not {"allow_ranges", "unsafe_allow_private_ranges", "deny_ranges"} & set(rendered)
    assert yaml.safe_load(egress.config((PVE_ENTRY,))) == json.loads(egress.config((PVE_ENTRY,)))


def test_the_entrys_exact_host_is_listed_beside_the_hosts_in_the_acl_and_nothing_else_of_it():
    acl = yaml.safe_load(egress.acl(["api.example.org"], (PVE_ENTRY,)))
    assert acl["default"]["allowed_domains"] == ["api.example.org", "node1.home.arpa"]
    assert "10.123.0.10" not in egress.acl(["api.example.org"], (PVE_ENTRY,))


def test_the_proxys_files_for_a_room_with_an_entry_differ_from_those_for_a_room_without():
    plain, pinned = files(proxyfiles.files(("api.example.org",))), files(proxyfiles.files(("api.example.org",), (PVE_ENTRY,)))
    assert pinned[egress.CONFIG_PATH.lstrip("/")] != plain[egress.CONFIG_PATH.lstrip("/")]
    assert json.loads(pinned[egress.CONFIG_PATH.lstrip("/")])["allow_addresses"] == ["10.123.0.10:8006"]
    assert "allow_addresses" not in json.loads(plain[egress.CONFIG_PATH.lstrip("/")])


def test_the_proxy_gets_the_name_as_its_own_hosts_line_so_it_resolves_to_the_pin_and_to_nothing_else():
    assert proxy_arguments(ROOM, {}, (PVE_ENTRY, HA_ENTRY))["extra_hosts"] == {"node1.home.arpa": "10.123.0.10", "ha.local": "fd00::7"}
    assert "extra_hosts" not in proxy_arguments(ROOM, {})


def test_room_a_is_allowed_its_address_and_room_b_is_not(broker, fake_docker):
    a = start(broker, lan=[PVE])
    b = start(broker, hosts=["example.org"])
    a_files, b_files = (files(proxy_of(fake_docker, room).archive) for room in (a, b))
    config_path, acl_path = egress.CONFIG_PATH.lstrip("/"), egress.ACL_PATH.lstrip("/")
    assert json.loads(a_files[config_path])["allow_addresses"] == ["10.123.0.10:8006"]
    assert "node1.home.arpa" in json.loads(a_files[acl_path])["default"]["allowed_domains"]
    assert "allow_addresses" not in json.loads(b_files[config_path]) and "10.123.0.10" not in b_files[config_path] + b_files[acl_path]
    assert "node1.home.arpa" not in b_files[acl_path]
    assert proxy_of(fake_docker, a).kwargs["extra_hosts"] == {"node1.home.arpa": "10.123.0.10"}
    assert "extra_hosts" not in proxy_of(fake_docker, b).kwargs


def test_a_room_with_only_an_entry_gets_a_network_a_proxy_and_the_proxy_variables(broker, fake_docker):
    room = start(broker, lan=[PVE])
    box = fake_docker.live[f"oa-room-{room}"]
    assert box.kwargs["network"] == f"oa-room-{room}" and "network_mode" not in box.kwargs
    assert box.kwargs["environment"]["HTTPS_PROXY"] == f"http://oa-room-{room}-proxy:4750"
    assert fake_docker.nets[f"oa-room-{room}"].kwargs["internal"] is True
    assert proxy_of(fake_docker, room).networks == [f"oa-room-{room}", "bridge"]


def test_two_rooms_of_one_plugin_with_different_entries_hold_only_their_own(broker, fake_docker):
    a, b = start(broker, lan=[PVE]), start(broker, lan=[{**HA}])
    config_path = egress.CONFIG_PATH.lstrip("/")
    assert json.loads(files(proxy_of(fake_docker, a).archive)[config_path])["allow_addresses"] == ["10.123.0.10:8006"]
    assert json.loads(files(proxy_of(fake_docker, b).archive)[config_path])["allow_addresses"] == ["[fd00::7]:8123"]


def test_the_entry_is_in_the_digest_a_ticket_is_on_and_only_when_there_is_one():
    plain = parse(derived())
    pinned = parse(derived(lan=[PVE]))
    assert pinned.digest() != plain.digest() and pinned.spec_digest == pinned.digest()
    assert parse(derived(lan=[{**PVE, "address": "10.123.0.11"}])).digest() != pinned.digest()
    assert parse(derived(lan=[{**PVE, "port": 8007}])).digest() != pinned.digest()
    assert parse(pinned.as_request()) == pinned
    assert "lan" not in plain.as_request()


def test_a_room_with_no_entry_keeps_the_digest_it_had_before_entries_existed():
    """Worked out on the code before `lan`: a room with none writes no key for it, so no ticket or stored digest of an older room moves."""
    old = parse({"command": ["true"], "plugin": "time", "workload": "ab" * 32, "spec_digest": "0" * 64, "hosts": ["api.example.com"],
                 "env": {"A": "1"}, "secret_names": ["token"]})
    assert old.digest() == "2a10cd3d104bdda9603cad207708ba91126c65b3ee20f030017d87cb35f2125e"


@pytest.mark.parametrize("bad", [{**PVE, "address": "127.0.0.1"}, {**PVE, "address": "10.0.0.0/8"}, {**PVE, "address": "169.254.169.254"},
                                 {**PVE, "host": "*.home.arpa"}, {**PVE, "port": 0}, {**PVE, "address": "172.17.0.1"}])
def test_the_broker_refuses_a_bad_entry_before_the_engine_is_asked(broker, fake_docker, bad):
    with pytest.raises(RoomSpecError):
        start(broker, lan=[bad])
    assert fake_docker.events == []


def test_the_policy_holds_an_entry_it_was_handed_to_the_same_rules_as_one_it_parsed():
    spec = parse(derived(lan=[PVE]))
    Policy().check(spec)
    for bad in (Lan("node1.home.arpa", "127.0.0.1", 8006, "http"), Lan("node1.home.arpa", "8.8.8.8", 8006, "http"),
                Lan("*.home.arpa", "10.123.0.10", 8006, "http"), Lan("node1.home.arpa", "10.123.0.10", 8006, "https", "md5:ab"),
                Lan("node1.home.arpa", "10.123.0.10", 8006, "https")):
        with pytest.raises(Refused) as refused:
            Policy().check(replace(spec, lan=(bad,)))
        assert refused.value.code == "lan_refused"


def test_a_room_of_the_brokers_own_reaches_no_host_of_the_owners_network():
    own = RoomSpec(image="registry.example/own@sha256:" + "ab" * 32, command=("true",), lan=(PVE_ENTRY,))
    with pytest.raises(Refused) as refused:
        Policy().check_own(own)
    assert refused.value.code == "own_has_lan"


def test_a_name_still_private_by_convention_stays_refused_in_hosts_whatever_the_entries_say(broker, fake_docker):
    with pytest.raises(Refused) as refused:
        start(broker, hosts=["node2.home.arpa"], lan=[PVE])
    assert refused.value.code == "private_host" and fake_docker.events == []


def test_an_address_inside_a_network_the_engine_manages_is_refused_before_anything_is_made(broker, fake_docker):
    network = type(fake_docker.nets["bridge"])
    fake_docker.nets["compose_default"] = network(fake_docker, "compose_default", {"subnet": "192.168.200.0/24"})
    fake_docker.nets["bridge"] = network(fake_docker, "bridge", {"subnet": "172.30.0.0/16"})       # an engine whose default bridge is elsewhere
    for address in ("192.168.200.7", "172.30.4.5"):
        with pytest.raises(Refused) as refused:
            start(broker, lan=[{**PVE, "address": address}])
        assert refused.value.code == "lan_docker_address", address
    assert fake_docker.events == [] and fake_docker.live == {}
    start(broker, lan=[PVE])                                  # the control: an address outside every managed subnet starts


def test_the_refusal_names_the_network_it_found_the_address_in(broker, fake_docker):
    """A stale network of another stack held a `192.168.0.0/20` range; "a network the container engine manages" sent the owner to `docker network ls` to find which."""
    fake_docker.nets["old_stack_egress"] = type(fake_docker.nets["bridge"])(fake_docker, "old_stack_egress", {"subnet": "192.168.0.0/20"})
    with pytest.raises(Refused) as refused:
        start(broker, lan=[{**PVE, "address": "192.168.7.31"}])
    assert "192.168.0.0/20" in str(refused.value) and "old_stack_egress" in str(refused.value)


def net_of(fake_docker, room: str) -> ipaddress.IPv4Network:
    (pool,) = fake_docker.nets[f"oa-room-{room}"].attrs["IPAM"]["Config"]
    return ipaddress.ip_network(pool["Subnet"])


def test_a_lan_rooms_network_is_addressed_away_from_the_owners_network_and_from_every_other_room(broker, fake_docker):
    """Left to the engine, the first free slot of its pool (`192.168.0.0/20` once the 172.x ones are taken) is the room's network, and the proxy, which has a connected route."""
    first, second = start(broker, lan=[{**PVE, "address": "192.168.7.31"}]), start(broker, lan=[PVE])
    assert net_of(fake_docker, first).subnet_of(lan.ROOM_POOL) and not net_of(fake_docker, first).overlaps(net_of(fake_docker, second))
    assert ipaddress.ip_address("192.168.7.31") not in net_of(fake_docker, first)


def test_a_room_with_no_lan_entry_leaves_its_network_to_the_engine(broker, fake_docker):
    room = start(broker, hosts=["api.example.org"])
    assert "IPAM" not in fake_docker.nets[f"oa-room-{room}"].attrs


def test_the_slot_is_never_one_that_holds_an_entry_or_overlaps_a_network_the_engine_has():
    first = lan.room_subnet("r", (), ())
    assert ipaddress.ip_network(first).subnet_of(lan.ROOM_POOL) and lan.room_subnet("r", (), ()) == first, "one room id, one slot: the pick is not random"
    inside = Lan("node1.home.arpa", str(ipaddress.ip_network(first)[5]), 8006, "http")
    assert lan.room_subnet("r", (), (inside,)) != first
    assert lan.room_subnet("r", (first,), ()) != first
    assert lan.room_subnet("r", (str(lan.ROOM_POOL.supernet(2)),), ()) is None, "a network over the whole pool leaves no slot"


def test_an_entry_the_engine_does_not_manage_starts(broker, fake_docker):
    room = start(broker, lan=[{**PVE, "address": "100.64.3.9"}])
    assert f"container.start oa-room-{room}-proxy" in fake_docker.events
