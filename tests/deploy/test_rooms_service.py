"""The rooms broker in compose and the uid table: the Docker socket is root on the host, exactly one service (`rooms`) holds it, with its own uid, no network, port or bearer, and a socket only the agent, the console and itself call."""

from __future__ import annotations

import posixpath
from pathlib import Path

import yaml

from tests.deploy.test_uid_table import load_table

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
#: Every file compose is run with: the base and the journey's overlay.
FILES = (COMPOSE, REPO / "deploy" / "journey.override.yml")
TABLE = REPO / "deploy" / "uids.table"
SOCKET = "/var/run/docker.sock"
#: A bind of any of these hands a container the engine's socket, under whatever name it carries.
PARENTS = {"/", "/var", "/var/run", "/run"}


class _Loader(yaml.SafeLoader):
    """Compose's merge tags read as the plain value they wrap."""


for _tag in ("!override", "!reset"):
    _Loader.add_constructor(_tag, lambda loader, node: loader.construct_object(node, deep=True)
                            if not isinstance(node, yaml.SequenceNode) else loader.construct_sequence(node, deep=True))


def _load(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)


def _services() -> dict:
    return _load(COMPOSE)["services"]


def _env(service: dict) -> dict:
    env = service.get("environment") or {}
    return dict(item.split("=", 1) for item in env) if isinstance(env, list) else {k: str(v) for k, v in env.items()}


def _reaches_engine(path: str) -> bool:
    path = posixpath.normpath(path)
    return path in PARENTS or path.endswith(".sock") or "docker.sock" in path


def engine_holders(docs: list[dict]) -> list[str]:
    """Every service, in any of the files, that reaches the Docker engine (a bind of the socket under any `.sock` name or of a parent, or `DOCKER_HOST`), and every named volume whose device is one."""
    found = set()
    for doc in docs:
        for name, svc in (doc.get("services") or {}).items():
            sources = [v.split(":")[0] if isinstance(v, str) else str(v.get("source")) for v in svc.get("volumes") or []]
            if any(src.startswith("/") and _reaches_engine(src) for src in sources) or "DOCKER_HOST" in _env(svc):
                found.add(name)
        for name, vol in (doc.get("volumes") or {}).items():
            device = str(((vol or {}).get("driver_opts") or {}).get("device") or "")
            if device and _reaches_engine(device):
                found.add(f"volume {name}")
    return sorted(found)


def _docs() -> list[dict]:
    return [_load(f) for f in FILES]


def test_exactly_one_service_holds_the_docker_socket_and_it_is_rooms_in_every_file_compose_is_run_with():
    assert [f.exists() for f in FILES] == [True] * len(FILES)
    assert engine_holders(_docs()) == ["rooms"]
    assert f"{SOCKET}:{SOCKET}" in _services()["rooms"]["volumes"]


def test_negative_control_a_second_holder_is_caught_however_it_is_spelled_or_wherever_it_is_added():
    docs = _docs()
    assert engine_holders(docs) == ["rooms"], "the fixture must start clean"

    def with_volume(service: str, volume, file: int = 0) -> list[dict]:
        copy = yaml.safe_load(yaml.safe_dump(docs))
        copy[file].setdefault("services", {}).setdefault(service, {}).setdefault("volumes", []).append(volume)
        return copy

    for spelling in ("/run/docker.sock:/run/docker.sock:ro", "/var/run:/host-run", "/run:/r:ro", "/tmp/engine.sock:/s",
                     "/var/run/../run/docker.sock:/s", {"type": "bind", "source": SOCKET, "target": "/x"}):
        assert engine_holders(with_volume("agent", spelling)) == ["agent", "rooms"], spelling
    assert engine_holders(with_volume("agent", "/var/run/docker.sock:/s", file=1)) == ["agent", "rooms"], "an overlay"
    assert engine_holders(with_volume("stub", "/run/docker.sock:/s", file=1)) == ["rooms", "stub"], "the journey's"
    env = yaml.safe_load(yaml.safe_dump(docs))
    env[0]["services"]["vault"]["environment"]["DOCKER_HOST"] = "unix:///x"
    assert engine_holders(env) == ["rooms", "vault"]
    named = yaml.safe_load(yaml.safe_dump(docs))
    named[0]["volumes"]["engine"] = {"driver": "local", "driver_opts": {"type": "none", "o": "bind", "device": SOCKET}}
    assert engine_holders(named) == ["rooms", "volume engine"]


def test_rooms_has_its_uid_row_its_three_hop_rows_and_a_volume_nothing_else_mounts():
    table = load_table(TABLE.read_text(encoding="utf-8"))
    assert "rooms" in table["service"]
    assert _services()["rooms"]["user"] == f"{table['service']['rooms']}:{table['group']}"
    assert sorted(h[0] for h in table["hop"] if h[1] == "rooms" and h[2] == "unix") == ["agent", "console", "rooms"]
    assert table["volume"]["roomslog"]["owner"] == "rooms"
    mounters = sorted(n for n, s in _services().items()
                      if any(str(v).split(":")[0] == "roomslog" for v in s.get("volumes") or []))
    assert mounters == ["rooms", "volume-init-room"]


def test_rooms_has_no_network_no_port_no_bearer_and_mounts_only_what_it_needs():
    svc = _services()["rooms"]
    assert svc["network_mode"] == "none" and "networks" not in svc and "ports" not in svc
    assert "env_file" not in svc, "the broker holds no bearer: its callers are named by uid"
    assert sorted(str(v).split(":")[0] for v in svc["volumes"]) == ["/var/run/docker.sock", "hops", "policy", "roomslog"]
    assert str(svc["volumes"][[str(v).split(":")[0] for v in svc["volumes"]].index("policy")]).endswith(":ro")
    assert svc["cap_drop"] == ["ALL"] and "cap_add" not in svc and svc.get("privileged") is not True
    assert svc["read_only"] is True and svc["security_opt"] == ["no-new-privileges:true"]


def test_the_broker_is_told_no_image_to_run_by_its_environment():
    """A plugin's image is the plugin store's word, read at every start."""
    assert "OPENASSIST_ROOMS_IMAGES" not in _env(_services()["rooms"])
