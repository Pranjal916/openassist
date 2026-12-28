"""The bridge in compose and the uid table: it parses what a community server sends and is handed the room's stream as a descriptor, so it has no network, port, bearer or Docker socket, one volume (the hop sockets) and a socket only the rooms broker calls."""

from __future__ import annotations

import ast
from pathlib import Path

from core.rooms.bridge.domain import protocol
from tests.deploy.test_rooms_service import TABLE, _docs, _env, _services, engine_holders
from tests.deploy.test_uid_table import load_table

REPO = Path(__file__).resolve().parents[2]
#: What a process with no network never names: a TCP or UDP socket, a name lookup, an HTTP stack, the Docker SDK.
NETWORK_NAMES = {"AF_INET", "AF_INET6", "create_connection", "create_server", "getaddrinfo", "gethostbyname", "urlopen"}
NETWORK_MODULES = ("docker", "http", "urllib.request", "ssl", "httpx", "httpx2", "httpcore", "requests", "aiohttp", "uvicorn",
                   "fastapi", "starlette")


def reaches_the_network(source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute | ast.Name):
            name = node.attr if isinstance(node, ast.Attribute) else node.id
            if name in NETWORK_NAMES:
                found.add(name)
        if isinstance(node, ast.Import):
            named = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            named = [f"{node.module}.{a.name}" for a in node.names]
            found |= {a.name for a in node.names} & NETWORK_NAMES
        else:
            continue
        found |= {m for m in named if any(m == lib or m.startswith(lib + ".") for lib in NETWORK_MODULES)}
    return found


def test_the_bridge_has_its_uid_row_and_the_two_hop_rows_that_name_it():
    table = load_table(TABLE.read_text(encoding="utf-8"))
    assert _services()["bridge"]["user"] == f"{table['service']['bridge']}:{table['group']}"
    assert table["service"]["bridge"] not in {uid for name, uid in table["service"].items() if name != "bridge"}
    assert sorted(h[0] for h in table["hop"] if h[1] == "bridge" and h[2] == "unix") == ["bridge", "rooms"]
    assert [h for h in table["hop"] if h[0] == "bridge" and h[1] != "bridge"] == [], "the bridge calls nobody"


def test_the_bridge_has_no_network_no_port_no_bearer_no_socket_and_one_volume():
    svc = _services()["bridge"]
    assert svc["network_mode"] == "none"
    assert not {"networks", "ports", "expose", "extra_hosts", "env_file", "group_add", "privileged", "cap_add"} & set(svc)
    assert [str(v).split(":")[0] for v in svc["volumes"]] == ["hops"]
    assert svc["read_only"] is True and svc["cap_drop"] == ["ALL"] and svc["security_opt"] == ["no-new-privileges:true"]
    assert (svc["mem_limit"], svc["cpus"], svc["pids_limit"]) == ("512m", 0.5, 128)
    assert svc["command"] == ["python", "-m", "core.cli", "bridge"] and _env(svc)["OPENASSIST_ROLE"] == "bridge"
    assert _env(svc)["OPENASSIST_HOP_DIR"] == "/run/hops"


def test_the_parent_and_the_most_rooms_at_their_ceilings_fit_the_containers_memory():
    """The sum of every room at its ceiling (beside `MAX_ROOMS`) is what the container must hold."""
    limit = _services()["bridge"]["mem_limit"]
    assert limit.endswith("m"), limit
    worst = protocol.PARENT_MEMORY_BYTES + protocol.MAX_ROOMS * (protocol.ROOM_BASE_BYTES + protocol.CHILD_MEMORY_BYTES)
    assert worst <= int(limit[:-1]) << 20, f"{worst >> 20} MiB at the ceilings against {limit}"
    assert protocol.MAX_ROOMS >= 2


def test_no_file_compose_is_run_with_gives_the_bridge_a_network_a_port_or_the_engine():
    assert "bridge" not in engine_holders(_docs())
    for overlay_file in _docs()[1:]:                            # the machine lane's and the journey's
        overlay = (overlay_file.get("services") or {}).get("bridge") or {}
        assert not {"networks", "ports", "network_mode", "volumes", "extra_hosts", "group_add"} & set(overlay)


def test_the_broker_names_the_bridge_and_waits_for_it():
    rooms = _services()["rooms"]
    assert _env(rooms)["OPENASSIST_MCP_URL"] == "http://bridge"
    assert rooms["depends_on"]["bridge"] == {"condition": "service_healthy"}


def test_the_bridges_code_names_no_socket_family_but_unix_and_no_network_library():
    sources = sorted((REPO / "core" / "rooms" / "bridge").rglob("*.py"))
    assert sources, "core/rooms/bridge is missing"
    for path in sources:
        assert reaches_the_network(path.read_text(encoding="utf-8")) == set(), str(path.relative_to(REPO))


def test_negative_control_the_scan_sees_every_spelling_of_a_network():
    for source in ("import socket\nsocket.socket(socket.AF_INET)\n", "from socket import create_connection\n",
                   "import http.client\n", "from urllib.request import urlopen\n", "import docker\n",
                   "from urllib import request\n", "from http import client\n",
                   "import socket\nsocket.getaddrinfo('x', 1)\n"):
        assert reaches_the_network(source), source
    assert reaches_the_network("import socket\nsocket.socket(socket.AF_UNIX)\nfrom urllib.parse import urlsplit\n") == set()
