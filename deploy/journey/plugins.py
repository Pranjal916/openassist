"""The shipped plugins in real rooms: filesystem, Google, GitHub and the browser."""

from __future__ import annotations

import base64
import json
import re
import secrets
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import kit as J


#: The image key of each plugin built or pulled this run: one image per plugin, however many walls use it.
_PLUGIN_KEYS: dict[str, str] = {}
_TOOL_LISTS = {"filesystem": "mcp-filesystem-1.0.2", "google-workspace": "workspace-mcp-2.2.1", "github": "github-mcp-server-2.1.0"}


#: Run IN `rooms` (it holds the engine's socket): one JSON request on stdin, so a token is the argument of no command, one JSON line out.
#: `image` pulls or builds the entry's image; `start` makes its room; `session` attaches the bridge and makes the calls; `stop` removes it.
#: `witnessed` is the broker's own road in one process: `Broker.start`, `Broker.call` on tickets signed with a key the broker is handed as
#: the sentinel's, `dial` run in the room inside the first call's window, `Broker.stop`, then `GET /v1/egress` by trace and by window.
#: With `keep`, `{{ref:<name>}}` is filled from the latest snapshot, and only WHICH spellings of the token were found is printed.
_PLUGIN_ROOM = r"""
import json, os, secrets, sys, time
from dataclasses import replace
from pathlib import Path
from core.plugins.adapters import checked
from core.rooms.adapters.bridge import HopBridge
from core.rooms.adapters.journal import SqliteJournal
from core.rooms.adapters.serve import bases_from, engine_from, images_from, policy_from
from core.rooms.app.broker import Broker
from core.rooms.app.gated import deliver
from core.rooms.domain.image import reference
from core.workload.spec import Mount, RoomSpec
from core.tools import outputfilter
want = json.loads(sys.stdin.read())
def found(text):      # which of the token's spellings (`_spellings`, sent by the journey) `text` holds
    return sorted(name for name, form in want["spellings"].items() if form in text)
listed = checked.load()[want["plugin"]]
entry = listed.entry
(server,) = entry.block.servers
launch = entry.launch[0]
bases = bases_from()
journal = SqliteJournal(Path("/tmp/journey-plugin-rooms"))
engine = engine_from({}, "journey", bases, journal.egress)
def held(secret):      # a typed token is the value as typed; an oauth row is hostd's grant, which `want` builds from the canary
    if secret.kind.value == "token":
        return want["token"]
    return json.dumps({"access_token": want["token"], "scopes": list(secret.scopes), "account": want["account"], "expiry": want["expiry"]})
def spec_of(rows, image=""):
    spec = RoomSpec(image=image, command=(launch.command, *launch.args), hosts=() if want.get("install") else tuple(server.hosts), env=dict(launch.env), plugin=entry.name,
                    workload=listed.source_digest, secret_names=tuple(sorted(s.name for s in rows)),
                    mounts=tuple(Mount(want["folder"], f.path, want["mode"]) for f in server.capabilities.files) if want.get("folder") and image else ())
    return replace(spec, spec_digest=spec.digest())
def begin():
    rows = () if want.get("install") else server.secrets      # an install room is given no host and no secret
    delivery = deliver([s.place() for s in rows], {s.name: held(s) for s in rows}, dict(launch.env), journal.has_shell(want["key"]))     # as the broker's start does
    engine.start(want["room"], spec_of(rows, reference(want["key"])), delivery)
def attached():
    fd = engine.attach(want["room"])
    try:
        return HopBridge().open(want["room"], fd, deadline_s=120)
    finally:
        os.close(fd)
def witnessed():
    import base64
    import docker
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from fastapi.testclient import TestClient
    from core.rooms.adapters.http import create_app
    from core.rooms.domain.grants import Grants
    from core.workload.spec import Refused
    from core.rooms.domain.ticket import wire_name
    from core.rooms.ports import Accepted, Handover
    from core.util.fingerprint import input_sha256
    signer, ns, cwd, rows = Ed25519PrivateKey.generate(), "work", "/workspace", server.secrets
    class Vault:      # hostd's answer to a start of this room: exactly the spec's secret names, here the canary's, and the tools the calls name
        def hand_over(self, room, spec, ticket, trace):
            return Handover({s.name: held(s) for s in rows}, tuple(ask["tool"] for ask in want["calls"]), tuple(s.place() for s in rows))
    class Store:      # the plugin store as the owner's accept left it: this entry at its source digest, running the image the journey built
        def accepted(self, plugin):
            return Accepted(listed.source_digest, None, want["key"])
        def checked(self, plugin):
            return None
        def folders(self):
            return {}
    class Dialling:
        def __init__(self, session):
            self._session, self.tools, self.pin, self.instructions, self.dialled = session, session.tools, session.pin, session.instructions, None
        def call(self, tool, arguments, **kw):
            if self.dialled is None and want.get("dial"):      # once, as the first call begins: inside its window, from inside the room, through the room's own proxy
                box = docker.DockerClient(base_url="unix://" + os.environ.get("OPENASSIST_DOCKER_SOCKET", "/var/run/docker.sock")).containers.get("oa-room-" + want["room"])
                code, said = box.exec_run(["python", "-c", want["dial"]])
                self.dialled = {"exit": code, "said": said.decode("utf-8", "replace")[-300:]}
            return self._session.call(tool, arguments, **kw)
        def close(self):
            self._session.close()
    class Bridge:
        def __init__(self):
            self._bridge, self.sessions = HopBridge(), []
            self.capacity = self._bridge.capacity
        def open(self, room, stream_fd, **kw):
            self.sessions.append(Dialling(self._bridge.open(room, stream_fd, **kw)))
            return self.sessions[-1]
    def ticket(broker, room, tool, arguments, span):
        now, name = int(time.time() * 1000), wire_name(entry.name, tool)
        claims = {"v": 3, "trace_id": want["trace"], "span_id": span, "cwd": cwd, "command_sha256": input_sha256(name, arguments, ns, cwd), "issued_ms": now,
                  "expires_ms": now + 60_000, "nonce": secrets.token_hex(8), "runner_boot": broker.boot_id(room), "kind": "plugin", "tool": name}
        body = json.dumps(claims, separators=(",", ":")).encode()
        b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        return f"{b64(body)}.{b64(signer.sign(body))}"
    bridge, since = Bridge(), int(time.time() * 1000) - 1000
    broker = Broker(engine, journal, policy_from({}, bases), Vault(), bridge=bridge, plugins=Store(), exec_key=signer.public_key(), clean=outputfilter.strip_secrets,
                    probe_image=bases.gate.image, egress=journal.egress, new_id=lambda: want["room"])
    import re
    def filled(arguments, said):
        ref = lambda m: next((hit[1] for text in reversed(said) if (hit := re.search(r'textbox "%s"[^\n]*?\[ref=(\w+)\]' % re.escape(m[1]), text))), "")
        return json.loads(re.sub(r"\{\{ref:([^}]+)\}\}", ref, json.dumps(arguments)))
    answers, room, said, kept = [], None, [], {}
    try:
        room = broker.start(spec_of(rows).as_request(), "journey-start-ticket", want["trace"])
        for ask in want["calls"]:
            arguments = filled(ask["arguments"], said) if want.get("keep") else ask["arguments"]
            try:
                got = broker.call(room, ask["tool"], arguments, ns, ticket(broker, room, ask["tool"], arguments, want["span"]))
                answers.append({"tool": ask["tool"], "refused": None})
                if want.get("keep"):
                    result = getattr(got, "result", got)
                    said.append(" ".join(str(part.get("text", "")) for part in result.get("content") or [] if isinstance(part, dict)))
                    answers[-1].update(leaked=found(said[-1] + json.dumps(result)), struck=(getattr(got, "stripped", None) or {}).get("secret", 0),
                                       marker=want["keep"] in said[-1])
            except Refused as exc:      # the broker would not take the ticket: the call never ran
                answers.append({"tool": ask["tool"], "refused": exc.code})
            except Exception as exc:      # the server's answer is not what is measured: what crossed the room's smokescreen is
                answers.append({"tool": ask["tool"], "refused": None, "error": type(exc).__name__})
    finally:
        if room is not None:
            if want.get("keep"):
                client = docker.DockerClient(base_url="unix://" + os.environ.get("OPENASSIST_DOCKER_SOCKET", "/var/run/docker.sock"))
                boxes = [client.containers.get(name) for name in ("oa-room-" + room, "oa-room-" + room + "-proxy")]
                kept["drivers"] = [box.attrs["HostConfig"]["LogConfig"]["Type"] for box in boxes]      # a plugin room keeps none (`recipe.room_arguments`)
                kept["logs"] = found("".join(box.logs().decode("utf-8", "replace") for box in boxes if box.attrs["HostConfig"]["LogConfig"]["Type"] != "none"))
            broker.stop(room)
    if want.get("keep"):
        kept["journal"] = found("".join(f.read_bytes().decode("utf-8", "replace") for f in Path("/tmp/journey-plugin-rooms").rglob("*") if f.is_file()))
    console = TestClient(create_app(broker, None, Grants()), client=("console", 50000))      # the console's own reads: by the trace, and by the time, which is the Overview's
    seen = console.get("/v1/egress", params={"trace": want["trace"]}).json()
    window = console.get("/v1/egress", params={"since_ms": since}).json()
    print(json.dumps({**seen, "answers": answers, "dial": next((s.dialled for s in bridge.sessions if s.dialled), None), "window": window, "kept": kept}))
try:
    if want["op"] == "image":
        broker = Broker(engine, journal, policy_from({}, bases), None, bridge=None, plugins=None, exec_key=None, clean=outputfilter.strip_secrets,
                        probe_image=bases.gate.image)
        print(json.dumps({"key": images_from(broker, engine, journal, bases).create(server.image.to_dict()).key}))
    elif want["op"] == "start":
        begin()
        print(json.dumps({"room": want["room"]}))
    elif want["op"] == "witnessed":
        witnessed()
    elif want["op"] == "session":
        session = attached()
        answers = []
        for ask in want.get("calls", []):
            try:
                answers.append(session.call(ask["tool"], ask["arguments"], deadline_s=30))
            except Exception as exc:
                answers.append({"error": type(exc).__name__ + ": " + str(exc)[:200]})
        print(json.dumps({"tools": {t["name"]: t.get("annotations") or {} for t in session.tools}, "answers": answers, "listed": list(session.tools)}))
        session.close()
    else:
        engine.remove(want["room"])
        print(json.dumps({"room": want["room"]}))
except Exception as exc:
    print(json.dumps({"error": type(exc).__name__ + ": " + str(exc)[:300]}))
"""


def _plugin_step(**want: object) -> dict:
    timeout = {"image": 1500, "start": 180, "session": 240, "witnessed": 420}.get(str(want["op"]), 120)
    return J.last_json(J._in_rooms_reading(_PLUGIN_ROOM, json.dumps(want), timeout=timeout)) or {"error": "the broker's container printed no answer"}


def _shipped(plugin: str) -> dict:
    """The checked entry as this checkout ships it, which the images of `rooms` were built from."""
    return next(row for row in (json.loads(file.read_text(encoding="utf-8")) for file in sorted((J.REPO / "config/plugins/checked").glob("*.json"))
                                if not file.name.startswith("_")) if row["name"] == plugin)


def _a_plugin_image(plugin: str) -> str:
    """The key the plugin's image is held under, or "" after saying why not."""
    if plugin not in _PLUGIN_KEYS:
        image = _shipped(plugin)["block"]["servers"][plugin]["image"]
        built = _plugin_step(op="image", plugin=plugin)
        J.say(f"the broker holds the {plugin} entry's image, {'pulled by its digest' if image['kind'] == 'oci' else 'built from the hashed lock'}",
            bool(built.get("key")), str(built.get("error", ""))[:300] or str(built.get("key"))[:12])
        if not built.get("key"):
            return ""
        _PLUGIN_KEYS[plugin] = built["key"]
    return _PLUGIN_KEYS[plugin]


def _the_plugin_walls_can_run(label: str) -> bool:
    if "rooms" in (J.compose("config", "--services", check=False).stdout or "").split():
        return True
    J._skip(label, "this stack has no `rooms` service")
    return False


def _tool_list(plugin: str) -> dict[str, dict]:
    """The tools the entry's server declares (`tests/plugins/tool_lists`), with their hints."""
    listed = json.loads((J.REPO / "tests" / "plugins" / "tool_lists" / f"{_TOOL_LISTS[plugin]}.json").read_text(encoding="utf-8"))["tools"]
    return {tool["name"]: _hints(tool.get("annotations")) for tool in listed}


def _hints(annotations: object) -> dict:
    """The two hints a posture is worked out from; other annotations do not move one."""
    return {k: v for k, v in (annotations if isinstance(annotations, dict) else {}).items() if k in ("readOnlyHint", "destructiveHint")}


def _said(result: dict) -> str:
    return " ".join(str(part.get("text", "")) for part in result.get("content") or [] if isinstance(part, dict)) + str(result.get("error", ""))


def _refused(result: dict) -> bool:
    return result.get("isError") is True or "error" in result


def _lists(seen: dict, declared: dict) -> tuple[bool, str]:
    """A session listed exactly the tools the entry was written over, and what differed if not."""
    tools = {name: _hints(found) for name, found in (seen.get("tools") or {}).items()}
    return tools == declared, str(seen.get("error", "")) or f"extra {sorted(set(tools) - set(declared))}, missing {sorted(set(declared) - set(tools))}"


def _left(room: str) -> list[list[str]]:
    """The containers and the networks the engine still holds with the room's label."""
    return [J._docker(*args).stdout.split() for args in (("ps", "-a", "-q", "--filter", f"label=openassist.room={room}"),
                                                        ("network", "ls", "-q", "--filter", f"label=openassist.room={room}"))]


def _on_its_own_network(box: str) -> tuple[bool, str]:
    """The room stands on one internal network of its own, whose only other peer is its smokescreen."""
    shown = J._docker("inspect", "-f", "{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}", box).stdout or ""
    peers = J._docker("network", "inspect", "-f", "{{.Internal}} {{range .Containers}}{{.Name}} {{end}}", box).stdout or ""
    return (shown.split() == [box] and peers.split()[:1] == ["true"] and set(peers.split()[1:]) == {box, f"{box}-proxy"},
            f"{shown.strip()} / {peers.strip()}")


#: The devices a kernel with tunnel modules puts in every new network namespace, down; bringing one up takes CAP_NET_ADMIN, which a room lacks.
FALLBACK_TUNNELS = frozenset({"tunl0", "gre0", "gretap0", "erspan0", "ip_vti0", "ip6_vti0", "sit0", "ip6tnl0", "ip6gre0"})


def _a_down_fallback_tunnel(box: str, name: str) -> bool:
    """`name` is a kernel fallback tunnel and its IFF_UP flag is off, read in the room itself."""
    if name not in FALLBACK_TUNNELS:
        return False
    flags = (J._docker("exec", box, "cat", f"/sys/class/net/{name}/flags").stdout or "").strip()
    return flags.startswith("0x") and not int(flags, 16) & 0x1


def assert_the_filesystem_plugin_lists_the_chosen_directory_with_no_network() -> None:
    """The filesystem plugin sees the folder the owner chose and nothing else, and has no network: with no folder (an install room) it
    still lists its tools; with the folder read-only it lists and reads it, is refused a path above it and a write into it."""
    label = "the filesystem plugin lists the chosen directory with no network"
    if not _the_plugin_walls_can_run(label) or not (key := _a_plugin_image("filesystem")):
        return
    folder = Path(tempfile.mkdtemp(prefix="oa-chosen-", dir=J.JOURNEY_HOME))
    folder.chmod(0o755)
    marker, words = f"journey-{secrets.token_hex(4)}.txt", f"words-{secrets.token_hex(4)}"
    (folder / marker).write_text(words, encoding="utf-8")
    (folder / marker).chmod(0o644)
    declared = _tool_list("filesystem")
    for how, chosen in (("with no folder", None), ("with the chosen folder", folder)):
        room = J.new_room_id()
        box = f"oa-room-{room}"
        asked = _plugin_step(op="start", plugin="filesystem", room=room, key=key, mode="ro", **({"folder": str(chosen)} if chosen else {}))
        J.say(f"the engine starts the filesystem room {how}", asked.get("room") == room, str(asked.get("error", ""))[:300])
        if asked.get("room") != room:
            continue
        try:
            if chosen:       # before the session: a server may leave when its stream is let go, and an exec needs a running room
                shown = J._docker("inspect", "-f", "{{.HostConfig.NetworkMode}} {{range .Mounts}}{{.Type}}:{{.Source}}:{{.Destination}}:{{.RW}} {{end}}",
                                box).stdout or ""
                interfaces = [row.split(":")[0].strip() for row in (J._docker("exec", box, "cat", "/proc/net/dev").stdout or "").splitlines()[2:]]
                proxies = (J._docker("ps", "-a", "-q", "--filter", f"name={box}-proxy").stdout or "").split()
                live = [name for name in interfaces if name != "lo" and not _a_down_fallback_tunnel(box, name)]
                J.say("the room has no network, no proxy beside it and no interface but loopback",
                    shown.split()[:1] == ["none"] and proxies == [] and "lo" in interfaces and live == [],
                    f"{shown.split()[:1]} proxies {proxies} interfaces {interfaces} up or not a fallback {live}")
                J.say("its one mount is the chosen folder, read-only, where the entry says", shown.split()[1:] == [f"bind:{folder}:/mnt:false"], shown.strip()[-200:])
            calls = [{"tool": "list_directory", "arguments": {"path": "/mnt"}}, {"tool": "read_text_file", "arguments": {"path": f"/mnt/{marker}"}},
                     {"tool": "list_directory", "arguments": {"path": "/"}},
                     {"tool": "write_file", "arguments": {"path": "/mnt/written.txt", "content": "x"}}] if chosen else []
            seen = _plugin_step(op="session", plugin="filesystem", room=room, calls=calls)
            J.say(f"the server lists the tools the entry was written over, {how}", *_lists(seen, declared))
            if chosen:
                listing, reading, above, writing = (seen.get("answers") or [{}] * 4)[:4]
                J.say("it lists the chosen folder and reads a file in it", marker in _said(listing) and words in _said(reading) and not _refused(listing),
                    (_said(listing) + _said(reading))[:200].replace(words, "<words>"))
                J.say("it is refused a path above the folder", _refused(above), _said(above)[:160])
                J.say("and a write into the folder, which is read-only", _refused(writing) and not (folder / "written.txt").exists(), _said(writing)[:160])
        finally:
            _plugin_step(op="stop", plugin="filesystem", room=room)
            left = _left(room)
            J.say(f"a stop removes the filesystem room {how}", left == [[], []], str(left))


#: Run IN the Google room as its uid: what its token file is and who else holds the token; it prints hashes, names and flags, never the token.
_TOKEN_PROBE = r"""
import hashlib, json, os
creds = "/tmp/creds/%s.json"
def mount_of(path):
    best = ("", "")
    for line in open("/proc/self/mountinfo"):
        parts = line.split()
        point, kind = parts[4], parts[parts.index("-") + 1]
        if (path == point or path.startswith(point.rstrip("/") + "/")) and len(point) >= len(best[0]): best = (point, kind)
    return best[1]
info = os.stat(creds)
doc = json.load(open(creds))
token = doc["token"].encode()
files, procs, server = [], [], {}
for root in ("/tmp", "/run", "/dev/shm", "/var/tmp", "/home", "/root"):
    for here, _, names in os.walk(root):
        for name in names:
            try:
                if token in open(os.path.join(here, name), "rb").read(): files.append(os.path.join(here, name))
            except OSError: pass
for pid in filter(str.isdigit, os.listdir("/proc")):
    for what in ("environ", "cmdline"):
        try:
            data = open("/proc/%%s/%%s" %% (pid, what), "rb").read()
        except OSError: continue
        if token in data: procs.append("%%s/%%s" %% (pid, what))
        if what == "cmdline" and data.split(b"\0")[:3] == [b"python", b"-m", b"main"]:
            server = {k.decode(): 1 for k, _, _ in (p.partition(b"=") for p in open("/proc/%%s/environ" %% pid, "rb").read().split(b"\0")) if k}
print(json.dumps({"mode": oct(info.st_mode & 0o7777), "uid": info.st_uid, "fs": mount_of(creds), "keys": sorted(doc),
                  "token": hashlib.sha256(token).hexdigest(), "refresh": doc.get("refresh_token"),
                  "client": [doc.get("client_id"), doc.get("client_secret")], "scopes": doc.get("scopes"), "files": files, "procs": procs,
                  "server": sorted(server)}))
"""


#: Run IN the Google room: a raw dial and a name lookup, then the proxy asked for each host. A 403 or 407 is smokescreen's refusal; a
#: tunnel, or any failure after one (this machine may be offline), means the ACL let the host through.
_HOSTS_PROBE = r"""
import json, os, socket, http.client, urllib.parse
def dial(host, port):
    try: socket.create_connection((host, port), 3).close(); return "connected"
    except OSError as e: return type(e).__name__
proxy = urllib.parse.urlsplit(os.environ["HTTPS_PROXY"])
def via(host):
    c = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=20)
    c.set_tunnel(host, 443)
    try: c.connect(); return "tunnelled"
    except OSError as e: return str(e)
try: socket.getaddrinfo("gmail.googleapis.com", 443); dns = True
except OSError: dns = False
print(json.dumps({"raw": dial("1.1.1.1", 443), "dns": dns, "via": {h: via(h) for h in %r}}))
"""


#: Refused beside the two it names: the refresh door, the sign-in page, another Google name, an address and a private one.
_REFUSED_HOSTS = ("oauth2.googleapis.com", "accounts.google.com", "www.google.com", "1.1.1.1", "10.0.0.1")


def _a_google_room(label: str, wall) -> None:
    """Starts the Google room with a canary access token, calls `wall(box, canary, volumes)`, stops it and says what the stop left."""
    if not _the_plugin_walls_can_run(label) or not (key := _a_plugin_image("google-workspace")):
        return
    canary, room = secrets.token_urlsafe(32), J.new_room_id()
    box = f"oa-room-{room}"
    asked = _plugin_step(op="start", plugin="google-workspace", room=room, key=key, token=canary, account=J.SECRET_ACCOUNT, expiry=J.SECRET_EXPIRY)
    J.say("the engine starts the Google room with a canary access token for its secret file", asked.get("room") == room, str(asked.get("error", ""))[:300])
    if asked.get("room") != room:
        return
    volumes = []
    try:
        volumes = (J._docker("inspect", "-f", "{{range .Mounts}}{{.Name}} {{end}}", box).stdout or "").split()
        wall(box, canary, volumes)
    finally:
        _plugin_step(op="stop", plugin="google-workspace", room=room)
    left = _left(room)
    kept = [name for name in (J._docker("volume", "ls", "-q").stdout or "").split() if name in volumes]
    J.say("a stop removes the Google room, its smokescreen, its network and both of its tmpfs volumes", left == [[], []] and not kept, f"{left} {kept}")


def _a_plugin_rooms_logs(box: str) -> tuple[list[str], str]:
    """The log drivers of a plugin room and its smokescreen, and every log the engine keeps of them and of the broker."""
    names = (box, f"{box}-proxy")
    drivers = (J._docker("inspect", "-f", "{{.HostConfig.LogConfig.Type}}", *names).stdout or "").split()
    read = [J._docker("logs", name) for name, driver in zip(names, drivers) if driver != "none"]
    return drivers, "".join((done.stdout or "") + (done.stderr or "") for done in (*read, J.compose("logs", "--no-color", "rooms", check=False)))


def assert_a_plugin_room_holds_its_token_as_a_file_and_nowhere_else() -> None:
    """rt-43: the Google room holds its access token in one 0400 tmpfs file of its uid, with no refresh token, no OAuth client and no
    other copy in a file, a process, `docker inspect` or a log; a stop takes the file with the room."""
    label = "a plugin room holds its token as a file and nowhere else"

    def wall(box: str, canary: str, volumes: list[str]) -> None:
        wanted = _shipped("google-workspace")["block"]["servers"]["google-workspace"]["secrets"][0]["scopes"]
        probe = J.last_json(J._docker("exec", box, "python", "-c", _TOKEN_PROBE % J.SECRET_ACCOUNT, timeout=120).stdout) or {}
        creds = f"/tmp/creds/{J.SECRET_ACCOUNT}.json"
        J.say("the token is a 0400 file of the room's uid on a tmpfs, and the only file anywhere the room can write that holds it",
            (probe.get("mode"), probe.get("uid"), probe.get("fs"), probe.get("files")) == ("0o400", 65520, "tmpfs", [creds])
            and probe.get("token") == J._sha(canary), json.dumps({k: v for k, v in probe.items() if k not in ("token", "keys", "scopes")}))
        J.say("the file holds the access token, the entry's scopes, a null refresh token and the renderer's placeholder for a client",
            probe.get("keys") == ["client_id", "client_secret", "expiry", "refresh_token", "scopes", "token"] and probe.get("refresh") is None
            and probe.get("client") == ["not-an-oauth-client"] * 2 and probe.get("scopes") == wanted, str({k: probe.get(k) for k in ("keys", "refresh", "client")}))
        J.say("no process's environment or command line holds the token", probe.get("procs") == [], str(probe.get("procs")))
        J.say("the server's environment names the account and no OAuth client",
            "USER_GOOGLE_EMAIL" in (probe.get("server") or []) and not [n for n in probe.get("server") or [] if n.startswith("GOOGLE_OAUTH")],
            str(probe.get("server")))
        inspected = J._the_room_as_the_engine_shows_it(box, volumes)
        drivers, logged = _a_plugin_rooms_logs(box)
        J.say("docker inspect of the room, its smokescreen, its network and its volumes holds no token", canary not in inspected)
        J.say("the room keeps no log on the engine, and its smokescreen's log and the broker's hold no token",
            drivers == ["none", "json-file"] and canary not in logged, str(drivers))

    _a_google_room(label, wall)


def assert_the_google_room_is_let_through_to_its_two_hosts() -> None:
    """The Google room's smokescreen lets a tunnel through to the entry's two hosts and nothing else (the proxy's list, not Google's
    answer), the room has no route and no name, and workspace-mcp starts from the token file alone."""
    label = "the google room is let through to its two hosts"

    def wall(box: str, canary: str, volumes: list[str]) -> None:
        hosts = _shipped("google-workspace")["block"]["servers"]["google-workspace"]["hosts"]
        J.say("the room is on its own network, which is internal, and its only peer is its smokescreen", *_on_its_own_network(box))
        seen = J.last_json(J._docker("exec", box, "python", "-c", _HOSTS_PROBE % ([*hosts, *_REFUSED_HOSTS],), timeout=180).stdout) or {}
        refused = {host: bool(re.search(r"\b40[37]\b", str((seen.get("via") or {}).get(host, "")))) for host in [*hosts, *_REFUSED_HOSTS]}
        J.say("a raw dial has no route and no name resolves, the entry's own hosts included",
            seen.get("raw") not in (None, "connected") and seen.get("dns") is False, f"{seen.get('raw')}, dns {seen.get('dns')}")
        J.say("both of the entry's hosts are let through by the smokescreen", not any(refused[host] for host in hosts) and set(seen.get("via") or {}) >= set(hosts),
            str({host: (seen.get("via") or {}).get(host) for host in hosts}))
        J.say("the refresh door, the sign-in page, another Google name, an address and a private one are refused",
            all(refused[host] for host in _REFUSED_HOSTS), str({host: (seen.get("via") or {}).get(host) for host in _REFUSED_HOSTS}))
        started = _plugin_step(op="session", plugin="google-workspace", room=box.removeprefix("oa-room-"))
        J.say("workspace-mcp starts from the token file alone and lists the tools the entry was written over",
              *_lists(started, _tool_list("google-workspace")))

    _a_google_room(label, wall)


#: Run in the room inside the first call's window: a tunnel to a host off the entry's list through the room's own proxy, which refuses it.
_UNLISTED_DIAL = r"""
import http.client, json, os, urllib.parse
proxy = urllib.parse.urlsplit(os.environ["HTTPS_PROXY"])
c = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=20)
c.set_tunnel(%r, 443)
try: c.connect(); said = "tunnelled"
except OSError as e: said = str(e)
print(json.dumps({"said": said}))
"""


_DIALLED_HOST = "oauth2.googleapis.com"


def assert_a_plugin_rooms_egress_is_kept_on_the_call_that_made_it() -> None:
    """The broker keeps what a plugin room sent out of its smokescreen on the call that made it: a real Gmail call's tunnel and a refused
    dial of the refresh door are rows on the ticket's trace and span, in the Overview's window too, and the proxy log was read whole."""
    label = "a plugin room's egress is kept on the call that made it"
    if not _the_plugin_walls_can_run(label) or not (key := _a_plugin_image("google-workspace")):
        return
    hosts = _shipped("google-workspace")["block"]["servers"]["google-workspace"]["hosts"]
    trace, span, room = secrets.token_hex(16), secrets.token_hex(8), J.new_room_id()
    seen = _plugin_step(op="witnessed", plugin="google-workspace", room=room, key=key, token=secrets.token_urlsafe(32), account=J.SECRET_ACCOUNT,
                        expiry=J.SECRET_EXPIRY, trace=trace, span=span, dial=_UNLISTED_DIAL % _DIALLED_HOST,
                        calls=[{"tool": "search_gmail_messages", "arguments": {"query": "from:journey-canary", "user_google_email": J.SECRET_ACCOUNT}}])
    J.say("the broker started the room and took the journey's ticket for the call", bool(seen.get("answers")) and not any(a.get("refused") for a in seen["answers"]),
        str(seen.get("error", ""))[:300] or str(seen.get("answers"))[:300])
    J.say("the broker's route answers for the trace of a plugin call it ran", isinstance(seen.get("rows"), list), str(seen.get("error", ""))[:300])
    rows = [row for row in seen.get("rows") or [] if row["kind"] == "conn"]
    ours = [row for row in rows if (row["call"] or {}).get("span") == span and (row["call"] or {}).get("trace") == trace]
    J.say("the connections the call opened are kept on the call's trace and span", bool(ours), json.dumps(rows)[:300])
    named = [row for row in ours if row["allowed"] and row["host"].rpartition(":")[0] in hosts]
    J.say("one is a tunnel to a host the entry lists, through the room's own smokescreen", bool(named), str([(r["host"], r["allowed"]) for r in ours]))
    sent = [row for row in named if not row["error"]]
    J.say("it carried bytes both ways, or the machine is offline and the row says why",
        all(row["bytes_in"] and row["bytes_out"] for row in sent) and (bool(sent) or all(row["error"] for row in named)), str([(r["bytes_in"], r["bytes_out"], r["error"]) for r in named]))
    refused = [row for row in ours if not row["allowed"] and row["host"].rpartition(":")[0] == _DIALLED_HOST]
    said = str((seen.get("dial") or {}).get("said", ""))
    J.say("a host off the entry's list, dialled from the room as the call began, is a deny row on the same span with nothing across",
        len(refused) == 1 and not refused[0]["bytes_in"] and not refused[0]["bytes_out"] and bool(re.search(r"\b40[37]\b", said)), f"{[(r['host'], r['allowed']) for r in ours]} {said[:120]}")
    J.say("no connection to a host off the entry's list was let through", all(not row["allowed"] for row in rows if row["host"].rpartition(":")[0] not in hosts),
        str([(r["host"], r["allowed"]) for r in rows]))
    windowed = [row for row in (seen.get("window") or {}).get("rows") or [] if row["kind"] == "conn" and (row["call"] or {}).get("span") == span and (row["call"] or {}).get("trace") == trace]
    J.say("the day's window, which is what the Overview reads, puts the same allow row and the same deny row on the call's trace and span",
        bool(windowed) and {row["conn"] for row in windowed} == {row["conn"] for row in ours}
        and any(row["allowed"] and row["host"].rpartition(":")[0] in hosts for row in windowed)
        and any(not row["allowed"] and row["host"].rpartition(":")[0] == _DIALLED_HOST for row in windowed), json.dumps((seen.get("window") or {}).get("rows"))[:300])
    J.say("the log was followed from before the room to its stop: no gap and no line that could not be read",
        not [row for row in seen.get("rows") or [] if row["kind"] == "gap"] and all(not w["gap"] and not w["unreadable"] for w in seen.get("rooms") or []) and bool(seen.get("rooms")),
        str(seen.get("rooms")))
    left = _left(room)
    J.say("and the room, its smokescreen and its network are gone", left == [[], []], str(left))


GATE_BUSYBOX = "/gate/busybox"
_GITHUB_FILE, _GITHUB_SERVER, _GITHUB_VARIABLE = "/run/secrets/github-token", "/server/github-mcp-server", "GITHUB_PERSONAL_ACCESS_TOKEN"

#: Run IN the room by its busybox: the token file's mode, owner, filesystem and hash, and every file and process that holds the token
#: (the pattern is the file itself, so the value is the argument of no command).
_GITHUB_TOKEN_PROBE = rf"""
B={GATE_BUSYBOX}; F={_GITHUB_FILE}
set -- $($B stat -c '%a %u' $F)
mode=$1; uid=$2
fs=$($B grep ' /run/secrets ' /proc/mounts | $B cut -d' ' -f3)
sum=$($B sha256sum < $F | $B cut -d' ' -f1)
files=$($B grep -rl -a -F -f $F /tmp /run /dev/shm /var/tmp /home 2>/dev/null | $B tr '\n' ' ')
procs=; server=
for p in /proc/[0-9]*; do
  n=${{p#/proc/}}
  if $B tr '\000' ' ' < $p/cmdline 2>/dev/null | $B grep -q '^{_GITHUB_SERVER} '; then server=$n; fi
  for w in environ cmdline; do
    if $B grep -q -a -F -f $F $p/$w 2>/dev/null; then procs="$procs $n/$w"; fi
  done
done
echo "mode=$mode"; echo "uid=$uid"; echo "fs=$fs"; echo "sum=$sum"
echo "files=$files"
echo "procs=$procs"
echo "server=$server"
"""


#: Run IN the room by its busybox: a direct dial of an address and of the first host, then a CONNECT to the room's proxy for each host.
#: Nothing is sent through a tunnel, so GitHub is dialled and never spoken to.
_GITHUB_HOSTS_PROBE = rf"""
B={GATE_BUSYBOX}
u=${{HTTPS_PROXY#http://}}; ph=${{u%%:*}}; pp=${{u##*:}}
$B nc -w 3 1.1.1.1 443 < /dev/null > /dev/null 2>&1 && echo "raw=connected" || echo "raw=none"
$B nc -w 3 "$1" 443 < /dev/null > /dev/null 2>&1 && echo "named=connected" || echo "named=none"
for h in "$@"; do
  line=$(printf 'CONNECT %s:443 HTTP/1.1\r\nHost: %s:443\r\n\r\n' "$h" "$h" | $B nc -w 5 "$ph" "$pp" 2>&1 | $B head -n 1 | $B tr -d '\r')
  echo "via $h $line"
done
"""


#: Refused beside the one it names: the web site (the server's OAuth sign-in), gists, raw and upload hosts, Copilot's API, an unlisted
#: name, an address and a private one.
_GITHUB_REFUSED_HOSTS = ("github.com", "gist.github.com", "raw.githubusercontent.com", "uploads.github.com", "api.githubcopilot.com",
                         "example.org", "1.1.1.1", "10.0.0.1")


def _facts(said: str) -> dict[str, str]:
    """The `name=value` lines a probe printed."""
    return {name: value for name, _, value in (line.partition("=") for line in said.splitlines()) if _}


def _a_github_room(label: str, wall) -> None:
    """Starts the GitHub room with a canary token, calls `wall(box, canary, volumes)` and stops it, saying what the stop left. The gate
    volume is the engine's, outlives every room and is kept."""
    if not _the_plugin_walls_can_run(label) or not (key := _a_plugin_image("github")):
        return
    canary, room = "github_pat_" + secrets.token_urlsafe(32), J.new_room_id()
    box = f"oa-room-{room}"
    asked = _plugin_step(op="start", plugin="github", room=room, key=key, token=canary)
    J.say("the engine starts the GitHub room with a canary token typed for its secret", asked.get("room") == room, str(asked.get("error", ""))[:300])
    if asked.get("room") != room:
        return
    volumes = []
    try:
        volumes = (J._docker("inspect", "-f", "{{range .Mounts}}{{.Name}} {{end}}", box).stdout or "").split()
        wall(box, canary, [name for name in volumes if name != J.GATE_VOLUME])
    finally:
        _plugin_step(op="stop", plugin="github", room=room)
    left = _left(room)
    present = (J._docker("volume", "ls", "-q").stdout or "").split()
    kept = [name for name in volumes if name != J.GATE_VOLUME and name in present]
    J.say("a stop removes the GitHub room, its smokescreen, its network and its tmpfs volume, and keeps the gate volume",
        left == [[], []] and not kept and J.GATE_VOLUME in present, f"{left} {kept}")


def assert_the_github_plugin_starts_behind_the_gate_from_a_typed_token() -> None:
    """rt-43: the GitHub server, whose image has no shell, runs under the pinned gate's busybox with the token as one 0400 tmpfs file and
    the one variable the server reads, held by no other file, process, inspect or log; as an install room it lists the same tools."""
    label = "the github plugin starts behind the gate from a typed token"
    if not _the_plugin_walls_can_run(label) or not (key := _a_plugin_image("github")):
        return
    declared = _tool_list("github")
    bare = J.new_room_id()
    asked = _plugin_step(op="start", plugin="github", room=bare, key=key, install=True)
    J.say("the engine starts the GitHub room as an install room is started: no host and no secret", asked.get("room") == bare, str(asked.get("error", ""))[:300])
    if asked.get("room") == bare:
        try:
            J.say("with no token it lists the tools the entry was written over", *_lists(_plugin_step(op="session", plugin="github", room=bare), declared))
        finally:
            _plugin_step(op="stop", plugin="github", room=bare)
        left = J._docker("ps", "-a", "-q", "--filter", f"label=openassist.room={bare}").stdout.split()
        J.say("a stop removes the install-shaped GitHub room", left == [], str(left))

    def wall(box: str, canary: str, volumes: list[str]) -> None:
        shown = J._the_room_as_inspected(box)
        mounts = {m["Destination"]: m for m in shown.get("Mounts", [])}
        args = shown.get("Args") or []
        J.say("the room runs under the busybox of the pinned gate volume, read-only, and the image's own Entrypoint and the entry's command follow the gate",
            shown.get("Path") == GATE_BUSYBOX and mounts.get("/gate", {}).get("Name") == J.GATE_VOLUME and mounts["/gate"].get("RW") is False
            and args[:2] == ["sh", "-c"] and args[-3:] == ["--", _GITHUB_SERVER, "stdio"], f"{shown.get('Path')} {args[-3:]} {json.dumps(mounts.get('/gate'))}")
        probe = _facts(J._docker("exec", box, GATE_BUSYBOX, "sh", "-c", _GITHUB_TOKEN_PROBE, timeout=120).stdout or "")
        J.say("the token is a 0400 file of the room's uid on a tmpfs, and the only file anywhere the room can write that holds it",
            (probe.get("mode"), probe.get("uid"), probe.get("fs"), probe.get("files", "").split(), probe.get("sum"))
            == ("400", "65520", "tmpfs", [_GITHUB_FILE], J._sha(canary)), json.dumps({k: v for k, v in probe.items() if k != "sum"}))
        server = probe.get("server", "")
        J.say("the server's process alone holds the token, in its environment", bool(server) and probe.get("procs", "").split() == [f"{server}/environ"],
            f"server {server or '-'}, holders {probe.get('procs', '').split()}")
        held = J._docker("exec", box, GATE_BUSYBOX, "sh", "-c", J._gate_probe(f"{GATE_BUSYBOX} ", _GITHUB_SERVER, _GITHUB_VARIABLE), timeout=60)
        J.say("and it is the variable the server reads, holding the typed token", (held.stdout or "").split()[:1] == [J._sha(f"{_GITHUB_VARIABLE}={canary}\n")],
            (held.stderr or held.stdout or "")[:200].replace(canary, "<token>"))
        beside = J._docker("exec", box, GATE_BUSYBOX, "env")
        J.say("a process the engine starts beside it does not see the variable", beside.returncode == 0 and _GITHUB_VARIABLE not in (beside.stdout or ""))
        write = J._docker("exec", box, GATE_BUSYBOX, "sh", "-c", ": > /gate/planted")
        J.say("nothing in the room can write to the gate", write.returncode != 0 and "Read-only" in (write.stderr or ""), (write.stderr or "")[:160])
        J.say("and the image really has no shell of its own", J._docker("exec", box, "/bin/sh", "-c", "true").returncode != 0)
        inspected = J._the_room_as_the_engine_shows_it(box, volumes)
        drivers, logged = _a_plugin_rooms_logs(box)
        J.say("docker inspect of the room, its smokescreen, its network and its volumes holds no token", canary not in inspected)
        J.say("the room keeps no log on the engine, and its smokescreen's log and the broker's hold no token",
            drivers == ["none", "json-file"] and canary not in logged, str(drivers))
        J.say("the server starts behind the gate and lists the tools the entry was written over",
            *_lists(_plugin_step(op="session", plugin="github", room=box.removeprefix("oa-room-")), declared))

    _a_github_room(label, wall)


def assert_the_github_plugin_is_let_through_to_api_github_com() -> None:
    """The GitHub room's smokescreen lets a tunnel through to api.github.com and nothing else (an offline 502 after the tunnel counts as let
    through), and the room has no route and no name."""
    label = "the github plugin is let through to api.github.com"

    def wall(box: str, canary: str, volumes: list[str]) -> None:
        hosts = _shipped("github")["block"]["servers"]["github"]["hosts"]
        J.say("the room is on its own network, which is internal, and its only peer is its smokescreen", *_on_its_own_network(box))
        asked = [*hosts, *_GITHUB_REFUSED_HOSTS]
        said = J._docker("exec", box, GATE_BUSYBOX, "sh", "-c", _GITHUB_HOSTS_PROBE, "probe", *asked, timeout=180).stdout or ""
        via = {host: rest for host, _, rest in (line.removeprefix("via ").partition(" ") for line in said.splitlines() if line.startswith("via "))}
        refused = {host: bool(re.search(r"\b40[37]\b", via.get(host, ""))) for host in asked}
        let_through = {host: via.get(host, "").startswith("HTTP/") and not refused[host] for host in hosts}
        facts = _facts(said)
        J.say("a direct dial has no route and the host's name does not resolve", (facts.get("raw"), facts.get("named")) == ("none", "none"), str(facts))
        J.say("api.github.com is let through by the smokescreen", all(let_through.values()) and set(via) >= set(hosts), str({host: via.get(host) for host in hosts}))
        J.say("github.com, its gist, raw and upload hosts, Copilot's API, an unlisted name, an address and a private one are refused",
            all(refused[host] for host in _GITHUB_REFUSED_HOSTS), str({host: via.get(host) for host in _GITHUB_REFUSED_HOSTS}))

    _a_github_room(label, wall)


#: A sign-in page served by no host: what is typed is printed back, the password literal, URL-encoded and in base64, beside the username.
_BROWSER_FORM = ('<label>Username <input aria-label="Username"></label> <label>Password <input type="password" aria-label="Password"></label>'
                 '<p id="echo">empty</p><script>for (const i of document.querySelectorAll("input")) i.oninput = () => {'
                 'const [u, p] = [...document.querySelectorAll("input")].map(e => e.value); document.getElementById("echo").textContent = '
                 '"user=" + u + " lit=" + p + " url=" + encodeURIComponent(p) + " b64=" + btoa(p)}</script>')

_BROWSER_PAGE = "data:text/html," + urllib.parse.quote(_BROWSER_FORM)
#: W4: a page that sends the browser to a host the entry does not list; a redirect is a new host, which the smokescreen decides like any other.
_REDIRECTED_HOST = "example.com"
_BROWSER_REDIRECT = "data:text/html," + urllib.parse.quote(f'<meta http-equiv="refresh" content="0;url=https://{_REDIRECTED_HOST}/">')
_BROWSER_MARKER = "journey-browser-user"
#: The name the model types for the saved password (`tests/plugins/test_browser_entry.py`).
_SECRET_NAME = "SITE_PASSWORD"


def _spellings(value: str) -> dict[str, str]:
    """`value` as a page may print it, written apart from the broker's own list (`core/rooms/domain/answer.py`)."""
    raw = value.encode()
    return {"literal": value, "json": json.dumps(value)[1:-1], "url": urllib.parse.quote(value, safe=""),
            "uri-component": urllib.parse.quote(value, safe="-_.!~*'()"), "form": urllib.parse.quote_plus(value),
            "html": value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"),
            "base64": base64.b64encode(raw).decode(), "base64-url": base64.urlsafe_b64encode(raw).decode().rstrip("=")}


def assert_the_browser_fills_its_saved_password_and_nothing_carries_it() -> None:
    """W1-W4: the browser types the saved password by its name and no spelling of it leaves the room (answers, logs, journal); the canary
    holds `& + % " < !` and a space so every encoding differs; a page that redirects to an unlisted host is refused."""
    label = "the browser fills its saved password and nothing carries it"
    if not _the_plugin_walls_can_run(label) or not (key := _a_plugin_image("browser")):
        return
    hosts = _shipped("browser")["block"]["servers"]["browser"]["hosts"]
    canary = f'Pw& {secrets.token_hex(4)}+%"<x!'
    trace, span, room = secrets.token_hex(16), secrets.token_hex(8), J.new_room_id()
    calls = [{"tool": "browser_navigate", "arguments": {"url": f"https://{hosts[0]}/login"}},
             {"tool": "browser_navigate", "arguments": {"url": _BROWSER_PAGE}}, {"tool": "browser_snapshot", "arguments": {}},
             {"tool": "browser_type", "arguments": {"target": "{{ref:Username}}", "text": _BROWSER_MARKER}},
             {"tool": "browser_type", "arguments": {"target": "{{ref:Password}}", "text": _SECRET_NAME}}, {"tool": "browser_snapshot", "arguments": {}},
             {"tool": "browser_navigate", "arguments": {"url": _BROWSER_REDIRECT}}, {"tool": "browser_snapshot", "arguments": {}}]
    seen = _plugin_step(op="witnessed", plugin="browser", room=room, key=key, token=canary, spellings=_spellings(canary), keep=_BROWSER_MARKER,
                        trace=trace, span=span, calls=calls)
    answers = seen.get("answers") or []
    J.say("the broker started the browser's room with the site password and took the journey's ticket for every call",
        len(answers) == len(calls) and not any(a.get("refused") or a.get("error") for a in answers),
        str(seen.get("error", ""))[:300] or str([(a.get("tool"), a.get("refused"), a.get("error")) for a in answers]))
    J.say("the page printed the username typed into it, so the search sees what the page prints", any(a.get("marker") for a in answers))
    J.say("the page printed the saved password, and every spelling of it left the broker as the marker",
        sum(a.get("struck") or 0 for a in answers) >= 2 and not any(a.get("leaked") for a in answers),
        str([(a.get("tool"), a.get("struck"), a.get("leaked")) for a in answers]))
    kept = seen.get("kept") or {}
    J.say("the room keeps no log on the engine, and its smokescreen's log and the rooms journal hold no spelling of it",
        kept.get("drivers") == ["none", "json-file"] and kept.get("logs") == [] and kept.get("journal") == [], str(kept))
    logged = J.compose("logs", "--no-color", check=False)
    text = (logged.stdout or "") + (logged.stderr or "")
    J.say("no service of the stack logged a spelling of it", not [name for name, form in _spellings(canary).items() if form in text],
        str([name for name, form in _spellings(canary).items() if form in text]))
    rows = [row for row in seen.get("rows") or [] if row["kind"] == "conn"]
    named = [(row["host"].rpartition(":")[0], row["allowed"]) for row in rows]
    J.say("the entry's own site was let through by the room's smokescreen (offline, the row says why)", any(ok and host in hosts for host, ok in named), str(named))
    J.say("a page that sends the browser to a host the entry does not list is refused by the room's smokescreen, and no such host is let through",
        (_REDIRECTED_HOST, False) in named and not any(ok for host, ok in named if host not in hosts), str(named))
    left = _left(room)
    J.say("and the room, its smokescreen and its network are gone", left == [[], []], str(left))
