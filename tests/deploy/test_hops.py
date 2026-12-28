"""The hop table (`deploy/uids.table`) against the compose file: every call one service makes to another is a table row, every `unix` row is a socket in compose (with its volume and the uid table), and a `tcp` row says why."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from core.util import hops

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
TABLE = REPO / "deploy" / "uids.table"
DOCKERFILE = REPO / "deploy" / "openassist.Dockerfile"

#: A party that is not a compose service. Its rows are `tcp` and carry the reason.
OUTSIDE = {"browser"}
URL = re.compile(r"https?://([A-Za-z0-9_.-]+)(?::\d+)?")
RUNNER_SOCKET = "OPENASSIST_RUNNER_SOCKET"


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def _env(service: dict) -> dict:
    env = service.get("environment") or {}
    if isinstance(env, list):
        env = dict(item.split("=", 1) for item in env)
    return {k: str(v) for k, v in env.items()}


def _mounts(service: dict, volume: str) -> bool:
    return any(str(v).split(":")[0] == volume for v in service.get("volumes") or [])


def _reads_table(service: dict) -> bool:
    return any((c.get("source") if isinstance(c, dict) else c) == "uid_table"
               for c in service.get("configs") or [])


def derived_hops(compose: dict) -> set[tuple[str, str]]:
    """(caller, callee) for every URL one service's environment holds that names another."""
    services = {n for n, s in compose["services"].items() if "volume-init" not in n}
    found: set[tuple[str, str]] = set()
    for name, svc in compose["services"].items():
        if name not in services:
            continue
        for key, value in _env(svc).items():
            for host in URL.findall(value):
                if host in services and host != name:
                    found.add((name, host))
        if RUNNER_SOCKET in _env(svc) and name != "runner":
            found.add((name, "runner"))
    return found


def problems(table: hops.Table, compose: dict) -> list[str]:
    out: list[str] = []
    services = compose["services"]
    rows = {(h.caller, h.callee): h for h in table.hops}

    for caller, callee in sorted(derived_hops(compose)):
        row = rows.get((caller, callee))
        if row is None:
            out.append(f"{caller} calls {callee} in compose and the hop table has no row for it")
        elif row.transport == "tcp" and not row.reason:
            out.append(f"{caller} -> {callee} stays tcp and the table gives no reason")
    derived = derived_hops(compose)
    for h in table.hops:
        if h.transport == "unix" and (h.caller in table.hosts or h.callee in table.hosts):
            # a hop to or from a host service: not a compose URL, so nothing in compose
            # makes the call; it is checked in Go.
            continue
        if h.transport == "tcp":
            if not h.reason:
                out.append(f"tcp hop {h.caller} -> {h.callee} has no reason")
            if h.callee not in services:
                out.append(f"tcp hop names {h.callee}, which is not a service")
            if h.caller not in services and h.caller not in OUTSIDE:
                out.append(f"tcp hop names {h.caller}, which is neither a service nor listed outside")
            continue
        for party in (h.caller, h.callee):
            if party not in services:
                out.append(f"unix hop {h.caller} -> {h.callee}: {party} is not a compose service")
        if h.caller != h.callee and (h.caller, h.callee) not in derived:
            out.append(f"unix hop {h.caller} -> {h.callee} is in the table and nothing in compose "
                       f"makes that call (a stale row)")

    for h in table.hops:
        if h.transport != "unix" or h.callee not in services or h.caller not in services:
            continue
        for name in {h.caller, h.callee}:
            svc = services[name]
            if h.callee in (compose.get("volumes") or {}):   # a callee on its own volume (the runner)
                socket_env = f"OPENASSIST_{h.callee.upper()}_SOCKET"
                if name == h.callee and socket_env not in _env(svc):
                    out.append(f"{name} has no {socket_env}")
                if not _mounts(svc, h.callee):
                    out.append(f"{name} is a party to the {h.callee} hop and does not mount `{h.callee}`")
            else:
                if _env(svc).get(hops.HOP_DIR_ENV) != "/run/hops":
                    out.append(f"{name} is a party to {h.caller} -> {h.callee} and sets no "
                               f"{hops.HOP_DIR_ENV}")
                if not _mounts(svc, "hops"):
                    out.append(f"{name} is a party to {h.caller} -> {h.callee} and does not "
                               f"mount the `hops` volume")
            if not _reads_table(svc):
                out.append(f"{name} checks or is checked against the hop table and is not "
                           f"given the `uid_table` config")

    # A callee nobody reaches over a port has no port: no published mapping, no listen env.
    tcp_callees = {h.callee for h in table.hops if h.transport == "tcp"}
    for callee in {h.callee for h in table.hops if h.transport == "unix"} - tcp_callees:
        svc = services.get(callee, {})
        if svc.get("ports"):
            out.append(f"{callee} is only called over its socket and publishes {svc['ports']}")
        for key in ("OPENASSIST_GATEWAY_ADDR", "OPENASSIST_PORT"):
            if key in _env(svc):
                out.append(f"{callee} is only called over its socket and still sets {key}")
        if "room" in (svc.get("networks") or []) and callee == "sentinel":
            out.append("the sentinel is only called over its socket and is still on the `room` network")
    return out


def _table() -> hops.Table:
    return hops.parse(TABLE.read_text(encoding="utf-8"), source=str(TABLE))


def test_every_co_located_hop_in_compose_is_in_the_table_and_on_its_socket():
    assert problems(_table(), _compose()) == []


def test_a_listener_with_no_tcp_row_binds_loopback():
    """The vault's only TCP caller is its own healthcheck, so a wildcard bind would be an open port with no `tcp` row; the console, which has one, binds wide."""
    table, compose = _table(), _compose()
    tcp_callees = {h.callee for h in table.hops if h.transport == "tcp"}
    assert "console" in tcp_callees and "vault" not in tcp_callees
    vault, console = compose["services"]["vault"], compose["services"]["console"]
    assert _env(vault).get("OPENASSIST_BIND_ADDR", "127.0.0.1") == "127.0.0.1"
    assert "0.0.0.0" not in vault["command"]
    assert "0.0.0.0" in console["command"]


def test_the_hops_volume_is_the_guards_closed_to_the_group_and_initialised_with_the_room_volumes():
    text = TABLE.read_text(encoding="utf-8")
    row = re.search(r"^volume\s+hops\s+(\S+)\s+(\d+)\s+(\S+)", text, re.M)
    assert row, "no `volume hops` row"
    mode = int(row.group(2), 8)
    assert mode & 0o2000 and not mode & 0o022, \
        f"mode {oct(mode)}: setgid, and no write for the group or anyone else, so the agent cannot create a callee's name"
    assert re.search(r"^initializer\s+volume-init-room\b.*\bhops\b", text, re.M)


def test_the_image_installs_the_table_aware_opener_for_every_python_in_a_container():
    """Fresh interpreters (the journey's probes, the healthchecks) reach a socket callee because the image turns the opener on."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "zz-openassist-hops.pth" in text and "install_from_env()" in text
    assert "OPENASSIST_HOP_DIR" in text

def test_the_console_asks_the_rooms_broker_over_its_socket():
    """The console asks the broker for images and install rooms: its table row lets its uid onto the socket, and its `OPENASSIST_ROOMS_URL` is what `problems` derives the row from."""
    table, compose = _table(), _compose()
    assert ("console", "rooms") in {(h.caller, h.callee) for h in table.hops if h.transport == "unix"}
    assert _env(compose["services"]["console"]).get("OPENASSIST_ROOMS_URL") == "http://rooms"
    assert ("console", "rooms") in derived_hops(compose)
    assert problems(table, compose) == []


# ------------------------------------------------------------ negative controls ---------

BROKER_ROW = r"^hop\s+console\s+rooms\s+unix\n"


def _drop_hops_mount(text, compose):
    compose["services"]["agent"]["volumes"] = [v for v in compose["services"]["agent"]["volumes"] if not str(v).startswith("hops:")]
    return text


def _runner_without(compose_key):
    def mutate(text, compose):
        runner = compose["services"]["runner"]
        if compose_key == "volumes":
            runner["volumes"] = []
        else:
            del runner["environment"]["OPENASSIST_RUNNER_SOCKET"]
        return text
    return mutate


def _set_env(service, key, value):
    def mutate(text, compose):
        compose["services"][service]["environment"][key] = value
        return text
    return mutate


def _drop_broker_url(text, compose):
    del compose["services"]["console"]["environment"]["OPENASSIST_ROOMS_URL"]
    return text


@pytest.mark.parametrize("mutate, needle", [
    (_set_env("vault", "OPENASSIST_CELL_URL", "http://agent:8081"), "vault calls agent"),
    (_drop_hops_mount, r"agent.*`hops` volume"),
    (_runner_without("volumes"), "does not mount `runner`"),
    (_runner_without("environment"), "runner has no OPENASSIST_RUNNER_SOCKET"),
    (_set_env("sentinel", "OPENASSIST_GATEWAY_ADDR", "0.0.0.0:8788"), r"sentinel.*OPENASSIST_GATEWAY_ADDR"),
    (lambda text, compose: text.replace("hop browser   console  tcp the owner's browser is not on this host's socket namespace", "hop browser   console  tcp"), "no reason"),
    (lambda text, compose: text + "hop vault console unix\n", "stale row"),
    (lambda text, compose: re.sub(BROKER_ROW, "", text, flags=re.M), "console calls rooms"),
    (_drop_broker_url, r"console -> rooms.*stale row"),
], ids=["a URL with no table row", "caller without the hops volume", "callee not mounting its own volume", "callee without its socket variable",
        "a callee given a port back", "a tcp row without a reason", "a stale unix row", "the broker row gone", "the broker URL gone"])
def test_negative_control_the_check_names_each_way_the_table_and_compose_can_drift(mutate, needle):
    text, compose = TABLE.read_text(encoding="utf-8"), yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    table = hops.parse(mutate(text, compose))
    assert any(re.search(needle, p) for p in problems(table, compose)), problems(table, compose)


def test_a_unix_hop_to_a_host_party_is_accepted_and_one_to_an_unknown_party_is_not():
    """The `host` row kind makes a room a party a `unix` hop may name; the same hop with the host row removed names a party with no uid, which the parser refuses."""
    text, compose = TABLE.read_text(encoding="utf-8"), _compose()
    hosted = hops.parse(text + "hop sentinel room unix\n")
    assert "room" in hosted.hosts and hosted.services["room"] == 65520
    assert ("sentinel", "room") in {(h.caller, h.callee) for h in hosted.hops}
    assert problems(hosted, compose) == []
    with pytest.raises(hops.HopError, match="no `service` row"):
        hops.parse((text + "hop sentinel room unix\n").replace("host room 65520", ""))
    with pytest.raises(hops.HopError, match="no `service` row"):
        hops.parse(text + "hop sentinel ghost unix\n")
    with pytest.raises(hops.HopError, match="already a party"):
        hops.parse(text + "host sentinel 65599\n")
