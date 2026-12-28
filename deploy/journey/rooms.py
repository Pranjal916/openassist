"""A room reaches only its spec's hosts, and its secrets reach it as files and nowhere else."""

from __future__ import annotations

import json
import re
import secrets

from . import kit as J


#: A listener in the engine host's own network namespace, standing for anything the host serves at 0.0.0.0: a room's
#: bridge address is an address on the host, which a room could dial past its smokescreen.
HOST_PORT = 47981
_HOST_LISTENER = f"{J.PROJECT}-hostlistener"
_LISTEN = (f"import socket, time\ns = socket.socket()\ns.bind(('0.0.0.0', {HOST_PORT}))\ns.listen()\ntime.sleep(300)\n")
_LISTENING = (f"import socket\nsocket.create_connection(('127.0.0.1', {HOST_PORT}), 3).close()\nprint('up')\n")

#: Run in the room: a raw dial and a lookup (the network is the wall), then the proxy for a listed, an unlisted and two
#: private hosts. A 407 is smokescreen's refusal; a tunnel, or a failure after it, means the ACL let the host through.
_ROOM_PROBE = (
    "import json, os, socket, http.client, urllib.parse\n"
    "def dial(host, port):\n"
    "    try: socket.create_connection((host, port), 3).close(); return 'connected'\n"
    "    except OSError as e: return type(e).__name__\n"
    "proxy = urllib.parse.urlsplit(os.environ['HTTPS_PROXY']).hostname\n"
    "def via(host, port):\n"
    "    c = http.client.HTTPConnection(proxy, 4750, timeout=15)\n"
    "    c.set_tunnel(host, port)\n"
    "    try: c.connect(); return 'tunnelled'\n"
    "    except OSError as e: return str(e)\n"
    "try: socket.getaddrinfo('example.org', 443); dns = True\n"
    "except OSError: dns = False\n"
    "rows = [r.split() for r in open('/proc/net/route').read().splitlines()[1:]]\n"
    "net = [r for r in rows if r[1] != '00000000' and r[2] == '00000000'][0]\n"
    "first = int.from_bytes(bytes.fromhex(net[1]), 'little')\n"
    "bits = bin(int.from_bytes(bytes.fromhex(net[7]), 'little')).count('1')\n"
    f"reach = [a for a in (socket.inet_ntoa((first + n).to_bytes(4, 'big')) for n in range(1, 16))\n"
    f"         if dial(a, {HOST_PORT}) == 'connected']\n"
    "print(json.dumps({'raw': dial('1.1.1.1', 443), 'dns': dns, 'host': dial('host.docker.internal', 11434),\n"
    " 'subnet': '%s/%d' % (socket.inet_ntoa(first.to_bytes(4, 'big')), bits), 'host_reach': reach,\n"
    " 'listed': via('example.org', 443),\n"
    " 'unlisted': via('example.com', 443), 'public_ip': via('1.1.1.1', 443), 'private': via('10.0.0.1', 443),\n"
    " 'metadata': via('169.254.169.254', 80)}))\n")


def assert_a_room_reaches_only_its_specs_hosts() -> None:
    """A room with `hosts` is alone with its smokescreen on an internal network: only its listed host gets through."""
    label = "a room reaches only its spec's hosts"
    if "rooms" not in (J.compose("config", "--services", check=False).stdout or "").split():
        J._skip(label, "this stack has no `rooms` service")
        return
    room = J.new_room_id()
    asked = J.last_json(J.in_rooms(J._ROOM_BY_ENGINE % (room, True, J.ROOM_IMAGE), timeout=90)) or {}
    J.say("the engine, in the broker's container, starts a room with a host list", asked.get("room") == room, str(asked))
    if asked.get("room") != room:
        return
    box, net = f"oa-room-{room}", f"oa-room-{room}"
    try:
        shown = J._docker("inspect", "-f", "{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}", box).stdout or ""
        peers = J._docker("network", "inspect", "-f", "{{.Internal}} {{range .Containers}}{{.Name}} {{end}}", net).stdout or ""
        J.say("the room is on its own network and no other", shown.split() == [net], shown.strip())
        J.say("that network is internal, and the room's only peer is its smokescreen",
            peers.split()[:1] == ["true"] and set(peers.split()[1:]) == {box, f"{box}-proxy"}, peers.strip())
        listening = J._docker("run", "-d", "--rm", "--network", "host", "--name", _HOST_LISTENER, J.ROOM_IMAGE, "python", "-c", _LISTEN)
        up = J._docker("exec", _HOST_LISTENER, "python", "-c", _LISTENING) if listening.returncode == 0 else listening
        J.say("a listener stands in the engine host's own network namespace", "up" in (up.stdout or ""),
            ((up.stdout or "") + (up.stderr or ""))[-160:])
        done = J._docker("exec", box, "python", "-c", _ROOM_PROBE, timeout=120)
        seen = J.last_json(done.stdout or "") or {}
        keys = ("listed", "unlisted", "public_ip", "private", "metadata")
        refused = {key: bool(re.search(r"\b40[37]\b", str(seen.get(key, "")))) for key in keys}
        J.say("a raw dial from the room to an address has no route", seen.get("raw") not in (None, "connected"), str(seen.get("raw")))
        J.say("the room cannot resolve a name off this machine, its listed host included", seen.get("dns") is False,
            "DNS IS AN OPEN CHANNEL FROM THE ROOM" if seen.get("dns") else str(seen.get("dns")))
        J.say("the room cannot reach the host machine", seen.get("host") not in (None, "connected"), str(seen.get("host")))
        J.say("the room's listed host is not refused by its smokescreen", not refused["listed"], str(seen.get("listed")))
        subnet = (J._docker("network", "inspect", "-f", "{{range .IPAM.Config}}{{.Subnet}}{{end}}", net).stdout or "").strip()
        J.say("no address on the room's own subnet reaches a service on the engine host",
            seen.get("host_reach") == [] and bool(subnet) and seen.get("subnet") == subnet,
            f"reached {seen.get('host_reach')} of {seen.get('subnet')}, the network's subnet is {subnet}")
        J.say("an unlisted host, by name or by public address, is refused by the smokescreen",
            refused["unlisted"] and refused["public_ip"], f"{seen.get('unlisted')}; {seen.get('public_ip')}")
        J.say("a private address is refused by the smokescreen", refused["private"] and refused["metadata"],
            f"{seen.get('private')}; {seen.get('metadata')}")
    finally:
        J._docker("rm", "-f", _HOST_LISTENER)
        J.in_rooms(J._ROOM_BY_ENGINE % (room, False, J.ROOM_IMAGE), timeout=90)
    left = [J._docker(*args).stdout.split() for args in (
        ("ps", "-a", "-q", "--filter", f"label=openassist.room={room}"),
        ("network", "ls", "-q", "--filter", f"label=openassist.room={room}"))]
    J.say("a stop removes the room, its smokescreen and its network", left == [[], []], str(left))


#: A launch value holding the grant's account, filled in by the broker after hostd answered (`layout.render`).
ACCOUNT_VARIABLE = "JOURNEY_USER"
SECRET_TEMPLATE = '{"token": "{{token}}", "expiry": "{{expiry}}"}'
_SECRET_ROOM = (
    "import json, sys\n"
    "from core.rooms.adapters.engine import DockerEngine\n"
    "from core.workload import layout\n"
    "from core.workload.spec import RoomSpec\n"
    "canary = sys.stdin.read()\n"
    "grant = json.dumps({'access_token': canary + '-granted', 'scopes': ['gmail.readonly'], 'account': %r, 'expiry': %r})\n"
    "rows = [layout.Place('pat', 'token', var=%r),\n"
    "        layout.Place('google', 'oauth', path='/tmp/creds/{{account}}.json', template=%r)]\n"
    "values = {'pat': canary, 'google': grant}\n"
    "room = %r\n"
    "engine = DockerEngine(owner='journey')\n"
    "try:\n"
    "    if %r:\n"
    "        spec = RoomSpec(image=%r, command=('sleep', '300'), hosts=('example.org',), secret_names=('google', 'pat'),\n"
    "                        env={%r: '{{account}}'})\n"
    "        engine.start(room, spec, layout.render(rows, values, spec.env))\n"
    "    else:\n"
    "        engine.remove(room)\n"
    "    print(json.dumps({'room': room}))\n"
    "except Exception as exc:\n"
    "    print(json.dumps({'error': type(exc).__name__ + ': ' + str(exc)[:200]}))\n")


#: Run in the room as its uid: what the server process (the `sleep` the gate execs) holds and what its secret files are,
#: as hashes, never a value; and the proxy its own variable names, for a listed and an unlisted host.
_SECRET_PROBE = r"""
import hashlib, http.client, json, os, time, urllib.parse
def sha(data): return hashlib.sha256(data).hexdigest()
def mount_of(path):
    best = ("", "")
    for line in open("/proc/self/mountinfo"):
        parts = line.split()
        point, kind = parts[4], parts[parts.index("-") + 1]
        if (path == point or path.startswith(point.rstrip("/") + "/")) and len(point) >= len(best[0]): best = (point, kind)
    return best
def facts(path):
    info, where = os.stat(path), mount_of(path)
    return {"mode": oct(info.st_mode & 0o7777), "uid": info.st_uid, "fs": where[1], "sha": sha(open(path, "rb").read())}
def server():
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")[:2] == [b"sleep", b"300"]: return pid
        except OSError: pass
for _ in range(100):
    pid = server()
    if pid: break
    time.sleep(0.1)
env = {}
if pid:
    for pair in open(f"/proc/{pid}/environ", "rb").read().split(b"\0"):
        name, _, value = pair.partition(b"=")
        env[name.decode()] = value
def via(host):
    proxy = urllib.parse.urlsplit(env["HTTPS_PROXY"].decode())
    c = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=15)
    c.set_tunnel(host, 443)
    try: c.connect(); return "tunnelled"
    except OSError as e: return str(e)
variable = env.get(%r)
print(json.dumps({
    "server": bool(pid), "variable": sha(variable) if variable is not None else None, "user": env.get(%r, b"").decode(),
    "proxy": {k: v.decode() for k, v in env.items() if k.lower() in ("https_proxy", "http_proxy", "no_proxy")},
    "exec_sees_variable": %r in os.environ,
    "files": {p: facts(p) for p in ("/run/secrets/pat", "/tmp/creds/%s.json")},
    "listed": via("example.org") if pid and "HTTPS_PROXY" in env else None,
    "unlisted": via("example.com") if pid and "HTTPS_PROXY" in env else None}))
"""


def _with_a_secret_room(label: str, wall) -> None:
    """Starts the secret room, calls `wall(box, canary, probe, volumes)`, stops it and says what was left."""
    if "rooms" not in (J.compose("config", "--services", check=False).stdout or "").split():
        J._skip(label, "this stack has no `rooms` service")
        return
    canary = secrets.token_urlsafe(32)
    room = J.new_room_id()
    asked = J.last_json(J._in_rooms_reading(_SECRET_ROOM % (J.SECRET_ACCOUNT, J.SECRET_EXPIRY, J.SECRET_VARIABLE, SECRET_TEMPLATE, room, True, J.ROOM_IMAGE,
                                                       ACCOUNT_VARIABLE),
                                        canary, timeout=120)) or {}
    J.say("the engine, in the broker's container, starts a room whose secrets are files", asked.get("room") == room, str(asked))
    if asked.get("room") != room:
        return
    box, volumes = f"oa-room-{room}", []
    try:
        probe = J.last_json(J._docker("exec", box, "python", "-c", _SECRET_PROBE % (J.SECRET_VARIABLE, ACCOUNT_VARIABLE, J.SECRET_VARIABLE, J.SECRET_ACCOUNT),
                                  timeout=120).stdout) or {}
        volumes = (J._docker("inspect", "-f", "{{range .Mounts}}{{.Name}} {{end}}", box).stdout or "").split()
        wall(box, canary, probe, volumes)
    finally:
        J._in_rooms_reading(_SECRET_ROOM % (J.SECRET_ACCOUNT, J.SECRET_EXPIRY, J.SECRET_VARIABLE, SECRET_TEMPLATE, room, False, J.ROOM_IMAGE, ACCOUNT_VARIABLE), "")
    left = [J._docker(*args).stdout.split() for args in (
        ("ps", "-a", "-q", "--filter", f"label=openassist.room={room}"),
        ("network", "ls", "-q", "--filter", f"label=openassist.room={room}"))]
    kept = [name for name in (J._docker("volume", "ls", "-q").stdout or "").split() if name in volumes]
    J.say("a stop removes the room, its smokescreen, its network and both of its tmpfs volumes", left == [[], []] and not kept,
        f"{left} {kept}")


def assert_no_secret_value_in_inspect_env_or_answers() -> None:
    """A room's secret is a file in the room and a variable in its server's process, and nowhere else (rt-43)."""
    label = "a room's secret value is in no inspect, environment, log or answer"

    def wall(box: str, canary: str, probe: dict, volumes: list[str]) -> None:
        inspected = J._the_room_as_the_engine_shows_it(box, volumes)
        logged = "".join((done.stdout or "") + (done.stderr or "") for done in (
            J._docker("logs", box), J.compose("logs", "--no-color", "rooms", check=False)))
        answered = J.in_rooms(J._ROOM_LIST)
        J.say("docker inspect of the room, its smokescreen, its network and its volumes holds no secret value, and the gate's variable "
            "is not in the container's configuration", canary not in inspected and J.SECRET_VARIABLE not in inspected)
        J.say("the room's logs and the broker's hold no secret value", canary not in logged)
        J.say("the broker's list of rooms holds no secret value", canary not in answered)
        made = '{"token": "%s-granted", "expiry": "%s"}' % (canary, J.SECRET_EXPIRY)
        files = probe.get("files") or {}
        wanted = {"/run/secrets/pat": J._sha(canary), f"/tmp/creds/{J.SECRET_ACCOUNT}.json": J._sha(made)}
        J.say("each secret is a 0400 file of the room's uid on a tmpfs, and the template rendered exactly",
            all(files.get(path, {}).get("mode") == "0o400" and files[path].get("uid") == 65520 and files[path].get("fs") == "tmpfs"
                and files[path].get("sha") == digest for path, digest in wanted.items()) and len(files) == 2,
            json.dumps({path: {k: v for k, v in found.items() if k != "sha"} for path, found in files.items()}))
        J.say("the server's own process holds the variable the gate exported, and it is the typed token",
            probe.get("server") is True and probe.get("variable") == J._sha(canary), f"server found: {probe.get('server')}")
        J.say("a process the engine starts beside the server does not see the variable", probe.get("exec_sees_variable") is False)
        J.say("the server's environment carries the account the grant named where the spec's launch value held the placeholder",
            probe.get("user") == J.SECRET_ACCOUNT, f"{ACCOUNT_VARIABLE}={probe.get('user')}")

    _with_a_secret_room(label, wall)


def assert_the_proxy_variables_reach_the_server() -> None:
    """The gate is no way around the proxy: the server it execs holds this room's proxy variables, and they route."""
    label = "the proxy variables reach the server the gate execs"

    def wall(box: str, canary: str, probe: dict, volumes: list[str]) -> None:
        proxy = f"http://{box}-proxy:4750"
        held = probe.get("proxy") or {}
        want = {**{name: proxy for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")},
                "NO_PROXY": "localhost,127.0.0.1,::1", "no_proxy": "localhost,127.0.0.1,::1"}
        J.say("the server holds every proxy variable, both spellings, naming its own room's smokescreen", held == want, str(held))
        J.say("and the variable the gate exported is in the same process", probe.get("variable") is not None)
        J.say("the listed host is let through the proxy the server's own variable names",
            probe.get("listed") is not None and not re.search(r"\b40[37]\b", str(probe.get("listed"))), str(probe.get("listed")))
        J.say("an unlisted host is refused by it", bool(re.search(r"\b40[37]\b", str(probe.get("unlisted")))), str(probe.get("unlisted")))

    _with_a_secret_room(label, wall)


#: The vault's room-secret route, asked with a ticket nobody minted.
_ROOM_SECRET_ASK = (
    "import json, urllib.error, urllib.request\n"
    "from core.util import hops\n"
    "hops.install()\n"
    "body = {'plugin': 'time', 'trace': 'journey-trace', 'spec_digest': 'cd' * 32, 'secret_names': ['a'], 'ticket': 'never-minted'}\n"
    "ask = urllib.request.Request('http://vault/v1/rooms/0123456789abcdef/secrets', method='POST',\n"
    "                             data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})\n"
    "try:\n"
    "    print(json.dumps({'status': urllib.request.urlopen(ask, timeout=20).status}))\n"
    "except urllib.error.HTTPError as exc:\n"
    "    print(json.dumps({'status': exc.code, 'said': exc.read().decode()[:300]}))\n")


def assert_a_rooms_secrets_leave_the_vault_for_the_broker_alone() -> None:
    """The vault's room-secret route answers the broker's uid alone, and refuses an unminted ticket before the vault is read."""
    label = "the vault hands a room's secrets to the rooms broker alone"
    if "rooms" not in (J.compose("config", "--services", check=False).stdout or "").split():
        J._skip(label, "this stack has no `rooms` service")
        return
    for who, ask in (("the agent", J.in_agent), ("the console", J.in_console)):
        seen = J.last_json(ask(_ROOM_SECRET_ASK)) or {}
        J.say(f"{who} is refused the room-secret route by the policy's grants",
            seen.get("status") in (401, 403) and "service-not-granted" in str(seen.get("said")), str(seen))
    done = J.compose("exec", "-T", "rooms", "python", "-c", _ROOM_SECRET_ASK, check=False, timeout=60)
    seen = J.last_json((done.stdout or "") + (done.stderr or "")) or {}
    J.say("the broker's uid reaches the route, and a ticket the sentinel never minted is refused",
        seen.get("status") == 403 and "no live decision" in str(seen.get("said")), str(seen))
    J._skip("a room's secret is handed over on a live ticket", "the sentinel's ticket needs a plugin's accepted spec, "
          "and no journey stack holds one; the walls are in tests/rooms/test_room_secrets_route.py")
