"""`tools/journey-sweep.sh` against a stub `docker`: it removes the journey's family of names and no other."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "journey-sweep.sh"

DOCKER_STUB = f'''#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
stub = os.environ["STUB"]
open(stub + "/calls", "a").write("docker " + " ".join(args) + "\\n")
if os.environ.get("STUB_DOWN"):
    sys.exit(1)
state = json.load(open(stub + "/state.json"))
kinds = {{"ps": "containers", "network": "networks", "volume": "volumes"}}
if args[0] in ("info", "image", "builder"):
    sys.exit(0)
if args[0] == "rm":
    args = ["ps"] + args
kind = kinds[args[0]]
rest = args[1:]
label = "label=com.docker.compose.project="
if "rm" in rest:
    names = [a for a in rest if a not in ("rm", "-f", "-v")]
    stuck = os.environ.get("STUB_STUCK", "")
    state[kind] = [o for o in state[kind] if o["name"] not in names or o["name"] == stuck]
    json.dump(state, open(stub + "/state.json", "w"))
    sys.exit(1 if stuck in names else 0)
filt = [a for a in rest if a.startswith(label)]
for o in state[kind]:
    if filt and o["project"] != filt[0][len(label):]:
        continue
    print(o["name"])
'''

OWNERS = [  # the owner's stack, project `openassist`, and things no sweep may touch
    {"name": "openassist-console-1", "project": "openassist"},
    {"name": "openassist_state", "project": "openassist"},
    {"name": "openassist-journeyman", "project": ""},
    {"name": "roomgate", "project": ""},
    {"name": "bridge", "project": ""},
    {"name": "a-box-named-oa-room-x", "project": ""},
]
JOURNEYS = [  # the journey's family: its project, its rooms, its proxies, its probe containers
    {"name": "openassist-journey-console-1", "project": "openassist-journey"},
    {"name": "openassist-journey_state", "project": "openassist-journey"},
    {"name": "openassist-journey-hostlistener", "project": ""},
    {"name": "oa-room-0123456789abcdef", "project": ""},
    {"name": "oa-room-0123456789abcdef-proxy", "project": ""},
    {"name": "something-compose-labelled", "project": "openassist-journey"},
]


def _setup(tmp_path: Path, rooms: str = "1", **env: str):
    stub, bin_ = tmp_path / "stub", tmp_path / "bin"
    stub.mkdir(); bin_.mkdir()
    state = {kind: [dict(o) for o in OWNERS + JOURNEYS] for kind in ("containers", "networks", "volumes")}
    (stub / "state.json").write_text(json.dumps(state))
    (bin_ / "docker").write_text(DOCKER_STUB); (bin_ / "docker").chmod(0o755)
    base = {k: v for k, v in os.environ.items() if k != "JOURNEY_SWEEP_ALL_ROOMS"}
    return stub, {**base, "PATH": f"{bin_}:{os.environ['PATH']}", "STUB": str(stub), **({"JOURNEY_SWEEP_ALL_ROOMS": rooms} if rooms else {}), **env}


def _run(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)


def _left(stub: Path) -> dict[str, list[str]]:
    return {kind: sorted(o["name"] for o in objs) for kind, objs in json.loads((stub / "state.json").read_text()).items()}


def test_it_removes_the_journeys_containers_networks_and_volumes_and_nothing_of_the_owners(tmp_path):
    stub, env = _setup(tmp_path)
    done = _run(env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[-1] == "journey-sweep: found 18, LEFT=0"  # six objects of the family, in each of three kinds
    keep = sorted(o["name"] for o in OWNERS)
    assert _left(stub) == {"containers": keep, "networks": keep, "volumes": keep}


def test_unless_the_engine_is_said_to_be_the_journeys_alone_it_takes_the_project_and_leaves_every_room(tmp_path):
    # a room's name carries no project and its owner label is a journal id the journey's `down -v` has removed: on an engine other
    # brokers share, `oa-room-*` is not provably this journey's, and the journey's own teardown is what removes its rooms
    stub, env = _setup(tmp_path, rooms="")
    done = _run(env)
    assert done.returncode == 0 and done.stdout.splitlines()[-1] == "journey-sweep: found 12, LEFT=0"  # four of the family, in each kind
    rooms = ["oa-room-0123456789abcdef", "oa-room-0123456789abcdef-proxy"]
    kept = sorted([o["name"] for o in OWNERS] + rooms)
    assert _left(stub) == {"containers": kept, "networks": kept, "volumes": kept}


def test_a_rooms_container_goes_with_its_anonymous_volumes(tmp_path):
    stub, env = _setup(tmp_path)
    _run(env)
    removals = [c for c in (stub / "calls").read_text().splitlines() if c.startswith("docker rm ")]
    assert len(removals) == 1 and removals[0].startswith("docker rm -f -v ")


def test_the_roomgate_volume_stays_a_cache_the_engines_rooms_share(tmp_path):
    stub, env = _setup(tmp_path)
    _run(env)
    assert "roomgate" in _left(stub)["volumes"]


def test_an_engine_that_cannot_be_reached_exits_2_and_removes_nothing(tmp_path):
    stub, env = _setup(tmp_path, STUB_DOWN="1")
    done = _run(env)
    assert done.returncode == 2 and "cannot reach the Docker engine" in done.stderr
    assert "LEFT=" not in done.stdout  # not "nothing left"
    assert not any(" rm " in c for c in (stub / "calls").read_text().splitlines())


def test_an_object_the_engine_will_not_remove_exits_1_and_says_how_many_stayed(tmp_path):
    stub, env = _setup(tmp_path, STUB_STUCK="oa-room-0123456789abcdef")
    done = _run(env)
    assert done.returncode == 1 and done.stdout.splitlines()[-1].endswith("LEFT=3")  # the one name, in each of three kinds
    assert "oa-room-0123456789abcdef" in _left(stub)["networks"]


def test_a_second_sweep_has_nothing_to_do(tmp_path):
    stub, env = _setup(tmp_path)
    assert _run(env).returncode == 0
    again = _run(env)
    assert again.returncode == 0 and again.stdout.splitlines()[-1] == "journey-sweep: found 0, LEFT=0"  # a journey that cleaned up shows 0


def test_it_names_the_project_the_journey_runs_under():
    journey = (REPO / "deploy" / "journey" / "kit.py").read_text()
    project = re.search(r'^PROJECT = "([^"]+)"', journey, re.M).group(1)
    assert re.search(r"^PROJECT=(\S+)", SCRIPT.read_text(), re.M).group(1) == project
    assert project != "openassist"  # the owner's stack: the sweep would be its `down -v`
    recipe = (REPO / "core" / "rooms" / "adapters" / "recipe.py").read_text()
    assert 'NAME_PREFIX, PROXY_SUFFIX = "oa-room-", "-proxy"' in recipe and "oa-room-" in SCRIPT.read_text()


def test_a_rooms_file_names_the_rooms_it_takes_and_a_checks_room_beside_them_stays(tmp_path):
    # The engine is shared with the checks (whose real-engine room tests start `oa-room-*` too), so with no all-rooms opt-in the
    # sweep takes the rooms this journey wrote to JOURNEY_ROOMS_FILE (deploy/journey.py's new_room_id) and nothing else of that name.
    listed = tmp_path / "journey-rooms"
    listed.write_text("0123456789abcdef\nnot-an-id\n../../etc\n\n")
    stub, env = _setup(tmp_path, rooms="", JOURNEY_ROOMS_FILE=str(listed))
    state = json.loads((stub / "state.json").read_text())
    checks = ["oa-room-fedcba9876543210", "oa-room-fedcba9876543210-proxy", "oa-room-0123456789abcdef0"]
    for kind in state:
        state[kind] += [{"name": n, "project": ""} for n in checks]
    (stub / "state.json").write_text(json.dumps(state))
    done = _run(env)
    assert done.returncode == 0 and done.stdout.splitlines()[-1] == "journey-sweep: found 18, LEFT=0", done.stdout
    kept = sorted([o["name"] for o in OWNERS] + checks)
    assert _left(stub) == {"containers": kept, "networks": kept, "volumes": kept}


def test_a_rooms_file_that_is_missing_or_empty_takes_no_room(tmp_path):
    for content in (None, ""):
        sub = tmp_path / ("none" if content is None else "empty")
        sub.mkdir()
        listed = sub / "journey-rooms"
        if content is not None:
            listed.write_text(content)
        stub, env = _setup(sub, rooms="", JOURNEY_ROOMS_FILE=str(listed))
        assert _run(env).returncode == 0
        assert "oa-room-0123456789abcdef" in _left(stub)["containers"]
