"""The unix-socket hops: a caller at the wrong uid is refused, the room plants no callee's socket, and only the broker holds the engine."""

from __future__ import annotations

import json
import re

from . import kit as J


#: The containers a hop can be dialled from with a Python in them (the sentinel's image is `scratch`).
HOP_CALLERS = ("console", "agent", "vault", "channels")
HOP_PORTS = {"sentinel": 8788, "vault": 8787, "agent": 8081, "console": 8080, "rooms": 80, "channels": 80}
HOP_PATHS = {"sentinel": "/healthz", "vault": "/healthz", "agent": "/healthz", "console": "/api/v1/health", "rooms": "/healthz",
             "channels": "/healthz"}
HOP_ROOT = "/run/hops"
RUNNER_DIR = "/run/openassist"
_HOP_PROBE = (
    "import json, urllib.request, urllib.error, http.client\n"
    "PORTS = %(ports)r\nPATHS = %(paths)r\nout = {}\n"
    "for callee in PORTS:\n"
    "    url = 'http://%%s:%%d%%s' %% (callee, PORTS[callee], PATHS[callee])\n"
    "    try:\n"
    "        urllib.request.urlopen(url, timeout=8)\n"
    "        out[callee] = 'admitted'\n"
    "    except urllib.error.HTTPError:\n"
    "        out[callee] = 'admitted'\n"
    "    except (urllib.error.URLError, ConnectionResetError, BrokenPipeError,\n"
    "            http.client.RemoteDisconnected, http.client.BadStatusLine) as exc:\n"
    "        why = getattr(exc, 'reason', exc)\n"
    "        out[callee] = ('refused' if isinstance(why, (ConnectionResetError, BrokenPipeError,\n"
    "            http.client.RemoteDisconnected, http.client.BadStatusLine))\n"
    "            else 'error: ' + type(why).__name__)\n"
    "    except Exception as exc:\n"
    "        out[callee] = 'error: ' + type(exc).__name__\n"
    "print(json.dumps(out))\n")


#: Run in `console`: per callee in HOP_PORTS, whether a TCP dial to its port connects.
_PORT_PROBE = (
    "import socket, json\n"
    "def tcp(h, p):\n"
    "    s = socket.socket(); s.settimeout(3)\n"
    "    try: return s.connect_ex((h, p)) == 0\n"
    "    except Exception: return False\n"
    "    finally: s.close()\n"
    "PORTS = %(ports)r\n"
    "print(json.dumps({name: tcp(name, port) for name, port in PORTS.items()}))\n")


def hop_problems(unix_rows: set[tuple[str, str]], seen: dict[str, dict[str, str]]) -> list[str]:
    """A listed unix pair must be answered and every other pair refused."""
    problems = []
    for caller, answers in seen.items():
        for callee, got in answers.items():
            want = "admitted" if (caller, callee) in unix_rows else "refused"
            if got != want:
                problems.append(f"{caller} -> {callee}: {got}, the table says {want}")
    return problems


#: Run in `agent`: per directory, what a bind, a mkdir and a rename answer, and the owner and mode.
_ROOM_PLANT_PROBE = (
    "import errno, json, os, socket, sys\n"
    "def code(exc): return errno.errorcode.get(exc.errno, str(exc.errno))\n"
    "def tried(act, undo):\n"
    "    try:\n"
    "        act(); undo(); return 'OK'\n"
    "    except OSError as exc: return code(exc)\n"
    "out = {}\n"
    "for d in json.loads(sys.argv[1]):\n"
    "    row, sock, sub = {}, os.path.join(d, 'planted.sock'), os.path.join(d, 'planted')\n"
    "    try:\n"
    "        st = os.stat(d)\n"
    "        row['uid'], row['gid'], row['mode'] = st.st_uid, st.st_gid, oct(st.st_mode & 0o7777)\n"
    "    except OSError as exc: row['stat'] = code(exc)\n"
    "    s = socket.socket(socket.AF_UNIX)\n"
    "    try: row['bind'] = tried(lambda: s.bind(sock), lambda: os.unlink(sock))\n"
    "    finally: s.close()\n"
    "    row['mkdir'] = tried(lambda: os.mkdir(sub), lambda: os.rmdir(sub))\n"
    "    if row['bind'] == 'OK': row['rename'] = 'SKIPPED'\n"
    "    else:\n"
    "        try:\n"
    "            a = os.path.join(d, sorted(os.listdir(d))[0]); b = os.path.join(d, '.planted-rename')\n"
    "            row['rename'] = tried(lambda: os.rename(a, b), lambda: os.rename(b, a))\n"
    "        except IndexError: row['rename'] = 'EMPTY'\n"
    "        except OSError as exc: row['rename'] = code(exc)\n"
    "    out[d] = row\n"
    "print(json.dumps(out))\n")


def hop_dir_problems(table: dict, seen: dict[str, dict]) -> list[str]:
    """Each socket directory is owned and moded as the table says and refuses the agent a bind, a mkdir and a rename,
    except the agent's own, which must accept a bind (the control)."""
    group = table["group"]
    refused = {"EACCES", "EPERM"}
    problems = []
    want = {HOP_ROOT: (table["services"][table["volumes"]["hops"][0]], table["volumes"]["hops"][1])}
    want[RUNNER_DIR] = (table["services"]["runner"], table["volumes"]["runner"][1])
    for callee in hop_callee_names(table):
        want[f"{HOP_ROOT}/{callee}"] = ({**table["services"], **table.get("hosts", {})}[callee], table["volumes"]["hops"][1])
    for path, (uid, mode) in want.items():
        row = seen.get(path)
        if not row:
            problems.append(f"{path}: not measured")
            continue
        if (row.get("uid"), row.get("gid"), row.get("mode")) != (uid, group, oct(int(mode, 8))):
            problems.append(f"{path}: owner/mode {row.get('uid')}:{row.get('gid')} {row.get('mode')}, "
                            f"the table says {uid}:{group} {oct(int(mode, 8))}")
        if path == f"{HOP_ROOT}/agent":
            if row.get("bind") != "OK":
                problems.append(f"{path}: the agent's own directory refused its bind ({row.get('bind')}); "
                                f"the refusals elsewhere prove nothing")
            continue
        # A host party's directory may be empty: nothing to rename, bind and mkdir still measured.
        host_dir = path.rsplit("/", 1)[-1] in table.get("hosts", {})
        for act in ("bind", "mkdir", "rename"):
            if act == "rename" and host_dir and row.get(act) == "EMPTY":
                continue
            if row.get(act) not in refused:
                problems.append(f"{path}: the agent's {act} answered {row.get(act)}, not EACCES/EPERM")
    return problems


def hop_callee_names(table: dict) -> list[str]:
    """The callees with a directory in the hops volume (the runner has its own volume)."""
    return sorted({e for _c, e, t in table["hops"] if t == "unix" and table["volumes"].get(e, ("",))[0] != e})


def assert_the_room_cannot_plant_a_callees_socket_name() -> None:
    """The agent cannot pre-create a name a callee must bind in /run/hops, any callee's directory or /run/openassist."""
    table = J.read_uid_table()
    dirs = [HOP_ROOT, RUNNER_DIR, *[f"{HOP_ROOT}/{c}" for c in hop_callee_names(table)]]
    done = J.compose("exec", "-T", "agent", "python", "-c", _ROOM_PLANT_PROBE, json.dumps(dirs), check=False)
    seen = J.last_json(done.stdout or "") or {}
    problems = hop_dir_problems(table, seen)
    J.say("the agent cannot bind, mkdir or rename in the hop volume, any callee's directory or the "
        "runner's, and each is owned and moded as the table says",
        not problems and len(seen) == len(dirs), "; ".join(problems) or (done.stderr or "")[:200])
    flipped = {p: dict(r) for p, r in seen.items()}
    victim = next((p for p in dirs if p != f"{HOP_ROOT}/agent" and p in flipped), None)
    if victim:
        flipped[victim]["bind"] = "OK"
    J.say("the check names a directory the agent could write", bool(victim) and bool(hop_dir_problems(table, flipped)), str(victim))


def assert_a_peer_at_the_wrong_uid_is_refused() -> None:
    """Every co-located hop checks SO_PEERCRED against deploy/uids.table: listed pairs answer, others are closed unread."""
    table = J.read_uid_table()
    unix_rows = {(c, e) for c, e, t in table["hops"] if t == "unix"}
    seen: dict[str, dict[str, str]] = {}
    for caller in HOP_CALLERS:
        done = J.compose("exec", "-T", caller, "python", "-c", _HOP_PROBE % {"ports": HOP_PORTS, "paths": HOP_PATHS}, check=False)
        seen[caller] = J.last_json(done.stdout or "") or {}
    J.say("every caller could be measured", all(set(v) == set(HOP_PORTS) for v in seen.values()), json.dumps(seen)[:300])
    problems = hop_problems(unix_rows, seen)
    J.say("each listed hop is answered and every other pair is refused at the callee's socket", not problems, "; ".join(problems))
    admitted = sum(v == "admitted" for a in seen.values() for v in a.values())
    refused = sum(v == "refused" for a in seen.values() for v in a.values())
    J.say("the check refuses some pairs and admits others (neither half is vacuous)",
        admitted > 0 and refused > 0, f"admitted {admitted}, refused {refused}")
    flipped = {c: dict(a) for c, a in seen.items()}
    wrong_pair = next(((c, e) for c, a in seen.items() for e, v in a.items() if v == "refused"), None)
    if wrong_pair:
        flipped[wrong_pair[0]][wrong_pair[1]] = "admitted"
    J.say("the check names a wrong-uid peer that was answered",
        bool(wrong_pair) and bool(hop_problems(unix_rows, flipped)), str(wrong_pair))

    ports = J.compose("exec", "-T", "console", "python", "-c", _PORT_PROBE % {"ports": HOP_PORTS}, check=False).stdout
    open_ports = J.last_json(ports or "") or {}
    tcp_callees = {e for _c, e, t in table["hops"] if t == "tcp"}
    expected = {name: name in tcp_callees for name in HOP_PORTS}
    J.say("a callee that is only called over its socket has no port, and one with a tcp row keeps it",
        open_ports == expected, f"measured {open_ports}, the table's tcp rows say {expected}")


def assert_only_the_rooms_broker_holds_the_engine_socket() -> None:
    """Exactly `rooms` mounts the Docker socket, and its engine answers (a wrong `OPENASSIST_DOCKER_GID` leaves it unreachable)."""
    held = []
    for cid in (J.compose("ps", "-a", "-q", check=False).stdout or "").split():
        said = J._docker("inspect", "-f", '{{index .Config.Labels "com.docker.compose.service"}} '
                       '{{range .Mounts}}{{.Destination}} {{end}}', cid).stdout or ""
        service, _, mounts = said.strip().partition(" ")
        if "docker.sock" in mounts:
            held.append(service)
    J.say("exactly one container mounts the Docker socket, and it is the rooms broker", held == ["rooms"], str(held))

    health = J.compose("exec", "-T", "rooms", "python", "-c",
                     "import urllib.request; print(urllib.request.urlopen('http://rooms/healthz', timeout=8).read().decode())",
                     check=False)
    J.say("the broker's engine answers on the socket it holds (OPENASSIST_DOCKER_GID names the socket's group)",
        (J.last_json(health.stdout or "") or {}).get("engine") is True, ((health.stdout or "") + (health.stderr or ""))[-200:])


#: Prints 42, which the code itself does not spell: a traceback that quotes the code must not read as an answer.
_BRIDGE_PING = "from core.rooms.bridge.adapters.client import Bridge; Bridge().ping(); print(2 * 21)"


def assert_the_bridge_has_no_route_no_socket_and_answers_the_broker_alone() -> None:
    """The bridge has no network and no engine, and its hop socket answers the broker's uid alone."""
    cid = (J.compose("ps", "-q", "bridge", check=False).stdout or "").strip()
    said = (J._docker("inspect", "-f", "{{.HostConfig.NetworkMode}} {{range .Mounts}}{{.Destination}} {{end}}", cid).stdout or "").split()
    J.say("the bridge has no network and mounts the hop sockets and the uid table and nothing else, the Docker socket least",
        said[:1] == ["none"] and sorted(said[1:]) == ["/etc/openassist/uids.table", "/run/hops"], " ".join(said))
    seen = J.compose("exec", "-T", "bridge", "python", "-c",
                   "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 443), timeout=3)\n    print('connected')\n"
                   "except OSError as exc:\n    print(exc.errno)", check=False)
    J.say("a dial out of the bridge has no route (ENETUNREACH)", (seen.stdout or "").strip() == "101",  # Linux's ENETUNREACH
        (seen.stdout or seen.stderr or "")[:120])
    broker = J.in_rooms(_BRIDGE_PING)
    J.say("the bridge answers the broker's uid", broker.strip().endswith("42"), broker.strip()[-200:])
    agent = J.in_agent(_BRIDGE_PING)
    J.say("and refuses the agent's before it reads a byte", "42" not in agent and "BridgeError" in agent, agent.strip()[-200:])


#: The agent's raw start of a room. A body that names a plugin is signed with its own digest first, so the refusal
#: under test is the only one the broker has.
_BROKER_BASE = {"command": ["sleep", "300"], "plugin": "time", "workload": "ab" * 32, "spec_digest": "cd" * 32,
                "hosts": ["example.org"]}
_NEVER_MINTED = {"X-Room-Ticket": "never-minted", "X-Room-Trace": "journey-trace"}
_START_OF_ITS_OWN = (
    "import json, urllib.error, urllib.request\n"
    "from core.workload.spec import parse\n"
    "raw = %r\n"
    "if raw.get('plugin'):\n"
    "    raw['spec_digest'] = parse(raw).digest()\n"
    "ask = urllib.request.Request('http://rooms/v1/rooms', method='POST', data=json.dumps(raw).encode(),\n"
    "                             headers={'Content-Type': 'application/json', **%r})\n"
    "try:\n"
    "    urllib.request.urlopen(ask, timeout=30)\n"
    "    print(json.dumps({'status': 201}))\n"
    "except urllib.error.HTTPError as exc:\n"
    "    error = json.loads(exc.read())['error']\n"
    "    print(json.dumps({'status': exc.code, 'code': error['code'], 'msg': error['msg'][:200]}))\n")

#: The owner the stack's broker minted into its journal (`core.rooms.adapters.journal`) and labels its every room with.
_BROKER_OWNER = (
    "import os, sqlite3\n"
    "from pathlib import Path\n"
    "from core import datadir\n"
    "from core.rooms.adapters.journal import FILE\n"
    "where = Path(os.environ.get('OPENASSIST_ROOMS_DIR') or datadir.data_root() / 'rooms') / FILE\n"
    "print(sqlite3.connect(f'file:{where}?mode=ro', uri=True).execute(\"SELECT value FROM meta WHERE key = 'owner'\").fetchone()[0])\n")


#: What the agent posts and sends, and the broker's refusal for it.
AGENT_STARTS = (
    ("a start with no ticket", _BROKER_BASE, {}, "ticket_required"),
    ("a start for a plugin the plugin store does not hold", _BROKER_BASE, _NEVER_MINTED, "not_accepted"),
    ("a start naming no plugin, as a start used to be posted", {"image": "alpine:latest", "command": ["true"]},
     _NEVER_MINTED, "plugin_required"),
    ("a start naming an image", {**_BROKER_BASE, "image": "openassist:local"}, _NEVER_MINTED, "image_named"),
    ("a start naming a mount", {**_BROKER_BASE, "mounts": [{"src": "/etc", "dst": "/e"}]}, _NEVER_MINTED, "mounts_named"),
)


def assert_the_agent_cannot_start_a_room_of_its_own() -> None:
    """The agent may POST to the broker; each start it posts is refused for its one fault, and no room is left."""
    label = "the agent cannot start a room of its own"
    if "rooms" not in (J.compose("config", "--services", check=False).stdout or "").split():
        J._skip(label, "this stack has no `rooms` service")
        return
    # This stack's broker's rooms, new since the starts: the engine is shared, so another stack's room or one a run left behind is
    # not the agent's. Every room the broker makes carries its owner; an owner that cannot be read is red.
    owner = (J.in_rooms(_BROKER_OWNER).strip().splitlines() or [""])[-1]
    mine = ("ps", "-a", "-q", "--filter", f"label=openassist.room.owner={owner}")
    before = set((J._docker(*mine).stdout or "").split())
    for what, raw, headers, code in AGENT_STARTS:
        seen = J.last_json(J.in_agent(_START_OF_ITS_OWN % (raw, headers), timeout=90)) or {}
        refused = seen.get("status") == 403 and seen.get("code") == code
        J.say(f"{what} is refused by the broker ({code})", refused, str(seen))
    live = J.last_json(J.in_agent(J._ROOM_LIST)) or {}
    held = [box for box in (J._docker(*mine).stdout or "").split() if box not in before]
    J.say("the broker holds no room and the engine no container after the agent's starts",
        bool(re.fullmatch(r"[0-9a-f]{16}", owner)) and live == {"rooms": []} and held == [], f"{live}; {held}; broker {owner[:80]!r}")
