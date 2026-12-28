"""The journey's scaffolding: its own project and home, compose and exec, HTTP, the room engine, and `say`."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]

#: This run's own `~/.openassist`, never the owner's: a throwaway directory `deploy/mint-secrets.sh` mints a fresh bearer set
#: into, set once by the runner. Every compose call exports it, so `${OPENASSIST_HOME}` in the `env_file:` lines resolves to it.
JOURNEY_HOME: Path | None = None
#: `config/policy.json` with the search host pointed at the stub (`write_journey_policy`), mounted by `journey.override.yml`.
JOURNEY_POLICY: Path | None = None
#: The compose variables that hand the stub the registry's key and the edge its trust file (`write_journey_tls`); empty for
#: `make journey`, whose registry name then answers nothing.
JOURNEY_TLS: dict[str, str] = {}
#: The registry host the stub answers for on the edge's network (`deploy/stub_provider.py`).
REGISTRY_HOST = "registry.modelcontextprotocol.io"
#: The public half of this run's exec-ticket key, derived from the freshly minted `sentinel.env` and exported to compose, never
#: read from the checkout's `.env`: the stack must verify with the key that matches the signing half this run minted.
JOURNEY_EXEC_PUBLIC_KEY: str = ""
#: The search host the journey's policy names, an alias of the stub.
SEARCH_HOST = "finder"
#: ITS OWN PROJECT. `docker-compose.yml` declares `name: openassist`, so a compose command that names no project acts on the
#: owner's live stack, and this run ends in `down -v` (`deploy/reset.sh`'s header).
PROJECT = "openassist-journey"
#: The door's own port, so a journey cannot collide with a stack on 8080.
PORT = 18080
#: A planted bearer of the real ones' shape (`secrets.token_urlsafe`, 43 characters) that opens nothing: it reaches the room's
#: environment through `journey.override.yml`, so the redactor's exact-match layer has a value of the room's own shape to catch.
LEAK_TOKEN = secrets.token_urlsafe(32)
#: What `core.util.redact` puts where a secret was (lockstep: `tests/deploy/test_journey_c7_output_wall.py`).
PLACEHOLDER = "[redacted]"
#: A word the C7 command prints beside the bearer: it survives redaction, so it proves the command ran.
OUTPUT_MARKER = "C7-OUTPUT-RAN"
#: The command the C7 wall asks the shell to run: the marker, the bearer and the bearer's LENGTH, the fingerprint only the real
#: value has (a mask applied before the call ran cannot produce it). The stub copies at most 80 characters into the call.
C7_COMMAND = f"t={LEAK_TOKEN};echo {OUTPUT_MARKER} $t ${{#t}}"

FAILURES: list[str] = []
CHECKS = 0


def _compose_files() -> list[Path]:
    # An override, not a variable: the main file's published port is a literal a test pins.
    return [REPO / "docker-compose.yml", REPO / "deploy" / "journey.override.yml"]


def compose(*args: str, check: bool = True, capture: bool = True,
            timeout: int = 600, stdin_text: str | None = None) -> subprocess.CompletedProcess:
    """One `docker compose` call on this project. A secret goes in on `stdin_text`, never as an argument or a variable."""
    cmd = ["docker", "compose", "-p", PROJECT, *[arg for f in _compose_files() for arg in ("-f", str(f))], *args]
    env = {**os.environ, "OPENASSIST_JOURNEY_PORT": str(PORT), "OPENASSIST_JOURNEY_LEAK_TOKEN": LEAK_TOKEN, **_policy_env()}
    # Real environment variables, which compose prefers over the checkout's `.env`: the journey never writes that file.
    if JOURNEY_HOME is not None:
        env["OPENASSIST_HOME"] = str(JOURNEY_HOME)
    if JOURNEY_EXEC_PUBLIC_KEY:
        env["OPENASSIST_EXEC_PUBLIC_KEY"] = JOURNEY_EXEC_PUBLIC_KEY
    return subprocess.run(cmd, cwd=REPO, check=check, timeout=timeout,
                          capture_output=capture, text=True, input=stdin_text, env=env)


def _policy_env() -> dict[str, str]:
    """The policy and TLS variables once written: without them the override falls back to the product's real search host."""
    return {**({"OPENASSIST_JOURNEY_POLICY": str(JOURNEY_POLICY)} if JOURNEY_POLICY else {}), **JOURNEY_TLS}


def _shared(path: Path) -> Path:
    path.chmod(0o644)  # readable by the containers' own uids (deploy/uids.table), which are not this user
    return path


def write_journey_policy(home: Path) -> Path:
    """The shipped `config/policy.json`, read each run, with the search pointed at the stub and its alias allowlisted."""
    policy = json.loads((REPO / "config" / "policy.json").read_text(encoding="utf-8"))
    policy["tool_hosts"] = {**policy.get("tool_hosts", {}), "web_search": f"http://{SEARCH_HOST}:9000"}
    policy["egress_allowlist"] = [*policy.get("egress_allowlist", []), SEARCH_HOST]
    (home / "policy").mkdir(mode=0o755, exist_ok=True)
    path = home / "policy" / "policy.json"
    path.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    return _shared(path)


#: Where a Linux guest keeps the roots its programs trust; the first that exists starts the edge's trust file.
SYSTEM_ROOTS = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem")


def write_journey_tls(home: Path) -> dict[str, str]:
    """A certificate for the registry's name, made for this run under `home`: the stub's key and chain (one PEM), the edge's trust
    file (the guest's roots and that certificate), and the compose variables that hand them over. No `openssl`, no files."""
    shared = home / "tls"
    shared.mkdir(mode=0o755, exist_ok=True)
    key, cert = shared / "registry.key", shared / "registry.crt"
    try:
        made = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={REGISTRY_HOST}",
                               "-addext", f"subjectAltName=DNS:{REGISTRY_HOST}", "-keyout", str(key), "-out", str(cert)],
                              capture_output=True, text=True, check=False)
    except FileNotFoundError:
        return {}
    roots = next((Path(p) for p in SYSTEM_ROOTS if Path(p).is_file()), None)
    if made.returncode != 0 or roots is None:
        return {}
    pem, trust = shared / "registry.pem", shared / "edge-roots.pem"
    pem.write_text(cert.read_text(encoding="utf-8") + key.read_text(encoding="utf-8"), encoding="utf-8")
    trust.write_text(roots.read_text(encoding="utf-8") + "\n" + cert.read_text(encoding="utf-8"), encoding="utf-8")
    for path in (key, cert, pem, trust):
        _shared(path)
    return {"OPENASSIST_JOURNEY_REGISTRY_PEM": str(pem), "OPENASSIST_JOURNEY_EDGE_ROOTS": str(trust),
            "OPENASSIST_JOURNEY_EDGE_SSL_CERT_FILE": "/app/journey-roots.pem"}


def say(label: str, ok: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    mark = "  ok  " if ok else "  FAIL"
    print(f"{mark}  {label}{(' — ' + detail) if detail else ''}", flush=True)
    if not ok:
        FAILURES.append(f"{label}{(': ' + detail) if detail else ''}")


#: The umask a service's PID 1 sets (`core.cli.entry`) and `docker exec` does not: a file a wall writes must be one the service would write.
_AS_THE_SERVICE = "import os as _os\n_os.umask(0o007)\n"


def _exec(service: str, python: str, timeout: int, stdin: str | None = None) -> str:
    """Python run in a service's container over the engine's own channel (no network needed); its stdout, then its stderr."""
    done = compose("exec", "-T", service, "python", "-c", python, check=False, timeout=timeout, stdin_text=stdin)
    return (done.stdout or "") + (done.stderr or "")


def in_agent(python: str, timeout: int = 60, stdin: str | None = None) -> str:
    return _exec("agent", _AS_THE_SERVICE + python, timeout, stdin)


def in_rooms(python: str, timeout: int = 60) -> str:
    """The rooms broker's container: its uid, and the engine socket it alone holds."""
    return _exec("rooms", python, timeout)


def in_runner(python: str, timeout: int = 60) -> str:
    """The runner, on `network_mode: none`, which holds `/workspace`."""
    return _exec("runner", python, timeout)


def in_console(python: str, timeout: int = 60, stdin: str | None = None) -> str:
    """The door, where the CLI and the stub's inspection live."""
    return _exec("console", _AS_THE_SERVICE + python, timeout, stdin)


def in_vault(python: str, timeout: int = 60) -> str:
    """The credentials process, the one container that mounts the `secrets` volume (the spend ledger)."""
    return _exec("vault", _AS_THE_SERVICE + python, timeout)


def _in_rooms_reading(python: str, stdin: str, timeout: int = 90) -> str:
    """`in_rooms` with a value on stdin, so a secret is the argument of no command."""
    return _exec("rooms", python, timeout, stdin)


def mint_journey_env(home: Path) -> None:
    """Mint this run's bearers under `home`, never the owner's `~/.openassist`. `mint-secrets.sh` is idempotent by refusal, so a
    fresh directory always gets a complete fresh set; and it never writes an exported `OPENASSIST_HOME` into the checkout's `.env`."""
    done = subprocess.run(["bash", str(REPO / "deploy" / "mint-secrets.sh")], cwd=REPO, check=False,
                          capture_output=True, text=True, env={**os.environ, "OPENASSIST_HOME": str(home)})
    if done.returncode != 0:
        raise SystemExit(f"journey: could not mint its own env files under {home}: "
                         f"{((done.stdout or '') + (done.stderr or '')).strip()}")


def _derive_exec_public_key(seed_base64: str) -> str:
    """The public half of the exec-ticket key from `sentinel.env`'s seed, as `mint-secrets.sh` derives it for a real install."""
    import base64

    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    except ImportError:
        # A bare python3 (the machine's guest): the product image derives it, the seed on stdin.
        done = subprocess.run(
            ["docker", "run", "--rm", "-i", "--network", "none", "openassist:local", "python", "-c",
             "import base64,sys;"
             "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K;"
             "from cryptography.hazmat.primitives.serialization import Encoding as E, PublicFormat as P;"
             "k=K.from_private_bytes(base64.b64decode(sys.stdin.read().strip()));"
             "print(base64.b64encode(k.public_key().public_bytes(E.Raw,P.Raw)).decode())"],
            input=seed_base64, capture_output=True, text=True, check=True, timeout=120)
        return done.stdout.strip()
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(seed_base64))
    return base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def env_file(name: str) -> dict[str, str]:
    """One of this run's minted per-service env files, as a dict."""
    assert JOURNEY_HOME is not None, "journey: env_file() called before JOURNEY_HOME was set"
    path = JOURNEY_HOME / "env" / name
    if not path.exists():
        raise SystemExit(f"journey: {path} is missing. `mint_journey_env()` should have written it "
                         f"under this run's own OPENASSIST_HOME.")
    pairs = (line.partition("=") for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.startswith("#") and "=" in line)
    return {key.strip(): value.strip() for key, _, value in pairs}


def call(url: str, *, method: str = "GET", body: dict | None = None, bearer: str = "",
         cookie: str = "", extra: dict | None = None, timeout: int = 20, opener=None):
    """One request: `(status, body, headers)`, never raising. A cookie arrives in `Set-Cookie` and goes back in `Cookie`."""
    headers = dict(extra or {})
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    if cookie:
        headers["Cookie"] = cookie
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    try:
        with (opener or urllib.request.build_opener()).open(
                urllib.request.Request(url, data=data, headers=headers, method=method), timeout=timeout) as response:
            return response.status, response.read().decode(errors="replace"), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace"), exc.headers
    except Exception as exc:                                                # noqa: BLE001
        return 0, f"{type(exc).__name__}: {exc}", None


def get(url: str, *, bearer: str = "", timeout: int = 10) -> tuple[int, str]:
    return call(url, bearer=bearer, timeout=timeout)[:2]


def post(url: str, body: dict, *, bearer: str = "", timeout: int = 30) -> tuple[int, str]:
    return call(url, method="POST", body=body, bearer=bearer, timeout=timeout)[:2]


def cookie_from(headers) -> str:
    """The `name=value` of the first cookie in a response, or "": a browser sends back the pair, not the attributes."""
    for raw in (headers.get_all("Set-Cookie") or []) if headers is not None else []:
        pair = raw.split(";", 1)[0].strip()
        if pair and "=" in pair and not pair.endswith("="):
            return pair
    return ""


class _Stop(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None


def form_post(url: str, fields: dict, *, cookie: str = "", timeout: int = 20):
    """A urlencoded form as a browser posts it, with its same-origin headers, stopping at the redirect: urllib would follow a 303
    as a GET and drop the cookie the wall is proving."""
    data = urllib.parse.urlencode(fields).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Origin": url.split("/api/")[0], "Sec-Fetch-Site": "same-origin"}
    if cookie:
        headers["Cookie"] = cookie
    try:
        with urllib.request.build_opener(_Stop).open(
                urllib.request.Request(url, data=data, headers=headers, method="POST"), timeout=timeout) as response:
            return response.status, response.read().decode(errors="replace"), response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace"), exc.headers
    except Exception as exc:                                                # noqa: BLE001
        return 0, f"{type(exc).__name__}: {exc}", None


def journey_env(**extra: str) -> dict[str, str]:
    """What a product script (`backup.sh`, `restore.sh`) needs to act on THIS stack: the project, the files and the home together;
    with the files alone, `restore.sh`'s `up` would publish the owner's port 8080."""
    env = {**os.environ, "OPENASSIST_PROJECT": PROJECT, "COMPOSE_FILE": ":".join(map(str, _compose_files())),
           **_policy_env(), **extra}
    if JOURNEY_HOME is not None:
        env.setdefault("OPENASSIST_HOME", str(JOURNEY_HOME))
    if JOURNEY_EXEC_PUBLIC_KEY:
        env.setdefault("OPENASSIST_EXEC_PUBLIC_KEY", JOURNEY_EXEC_PUBLIC_KEY)
    return env


def last_json(said: str):
    """The last line that decodes, or None: a warning on stderr lands after the script's one JSON line."""
    for line in reversed((said or "").strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


def stub_says(path: str, body: dict | None = None) -> dict:
    """Ask the stub what it has seen, or arm it, from the console: it publishes no port, and the room cannot reach it."""
    raw = json.dumps(body) if body is not None else None
    said = in_console(
        "import urllib.request\n"
        f"url = {json.dumps('http://stub:9000' + path)}\n"
        f"raw = {raw!r}\n"  # repr, not json.dumps: this builds Python, where `null` is an undefined name
        "request = urllib.request.Request(\n"
        "    url, data=(raw.encode() if raw else None),\n"
        "    method=('POST' if raw else 'GET'),\n"
        "    headers={'Content-Type': 'application/json'})\n"
        "print(urllib.request.urlopen(request, timeout=15).read().decode())")
    return last_json(said) or {}


def a_turn(bearer: str, session_id: str, body: dict, timeout: int = 240,
           on_first_frame=None, on_frame=None) -> dict:
    """POST one chat at the door and read its event stream to the end: the frames decoded and in order, the first `delta` and the
    end timed. A stream that never opened is `failed`, never raised. `on_frame` hears each frame as it arrives."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}/api/v1/sessions/{session_id}/chat", data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {bearer}", "Content-Type": "application/json", "Accept": "text/event-stream"})
    out: dict = {"names": [], "frames": [], "first_delta": None, "done_at": None, "deltas": 0, "failed": None}
    started, name = time.time(), ""
    try:
        with urllib.request.urlopen(request, timeout=timeout) as stream:
            for raw in stream:
                line = raw.decode(errors="replace").strip()
                if line.startswith("event: "):
                    name = line[7:].strip()
                    out["names"].append(name)
                    # The door follows the run once a frame of the run's own has come (`accepted` is the door's).
                    if on_first_frame is not None and name != "accepted":
                        on_first_frame()
                        on_first_frame = None
                    # `delta` alone: a `span` lands before the run settles, so it proves no streaming.
                    if name == "delta":
                        out["deltas"] += 1
                        if out["first_delta"] is None:
                            out["first_delta"] = time.time() - started
                    if name in ("done", "error"):
                        out["done_at"] = time.time() - started
                elif line.startswith("data: "):
                    payload = last_json(line[6:])
                    out["frames"].append((name, payload))
                    if on_frame is not None:
                        on_frame(name, payload)
                    if name in ("done", "error"):
                        break
    except Exception as exc:                                                # noqa: BLE001
        out["failed"] = f"{type(exc).__name__}: {exc} after {out['names']}"
    return out


def frame_of(turn: dict, name: str) -> dict:
    """The first frame of a kind from `a_turn`, or an empty dict."""
    return next((payload for seen, payload in turn["frames"] if seen == name and isinstance(payload, dict)), {})


def a_session(bearer: str, title: str) -> str | None:
    code, said = post(f"http://127.0.0.1:{PORT}/api/v1/sessions", {"title": title}, bearer=bearer)
    found = last_json(said) or {}
    if not found.get("id"):
        say(f"a session could be created for {title!r}", False, f"HTTP {code}: {said[:140]}")
        return None
    return str(found["id"])


#: `deploy/uids.table`, the one source for who each trusted service is and what each volume belongs to; read fresh.
UID_TABLE = REPO / "deploy" / "uids.table"


def read_uid_table(text: str | None = None) -> dict:
    """`{group, services: {name: uid}, hosts: {name: uid}, volumes: {name: (owner, dir, file)}, hops: [(caller, callee, transport)]}`."""
    text = UID_TABLE.read_text(encoding="utf-8") if text is None else text
    table: dict = {"group": 0, "services": {}, "hosts": {}, "volumes": {}, "hops": []}
    for raw in text.splitlines():
        words = raw.split("#")[0].split()
        if not words:
            continue
        if words[0] == "hop":
            table["hops"].append((words[1], words[2], words[3]))
        elif words[0] == "group":
            table["group"] = int(words[1])
        elif words[0] in ("service", "host"):
            mine, other = ("services", "hosts") if words[0] == "service" else ("hosts", "services")
            if words[1] in table[other]:
                raise ValueError(f"uids.table: {words[0]} {words[1]!r} is already a {other[:-1]}")
            table[mine][words[1]] = int(words[2])
        elif words[0] == "volume":
            table["volumes"][words[1]] = (words[2], words[3], words[4])
    return table


#: The image a wall's room runs: built already, with the Python the probes run in. The walls drive the ENGINE from inside
#: `rooms` (no journey stack holds a plugin's spec to ticket a broker start with), under an owner of their own, so the
#: broker's sweep leaves the room to the wall's stop and, failing that, to the teardown (`ROOMS_STARTED`).
ROOM_IMAGE = "openassist:local"
_ROOM_LIST = (
    "import json, urllib.request\n"
    "print(json.dumps(json.loads(urllib.request.urlopen('http://rooms/v1/rooms', timeout=30).read())))\n")
_ROOM_BY_ENGINE = (
    "import json\n"
    "from core.rooms.adapters.engine import DockerEngine\n"
    "from core.workload.spec import RoomSpec\n"
    "engine = DockerEngine(owner='journey')\n"
    "room = %r\n"
    "try:\n"
    "    if %r:\n"
    "        engine.start(room, RoomSpec(image=%r, command=('sleep', '300'), hosts=('example.org',)))\n"
    "    else:\n"
    "        engine.remove(room)\n"
    "    print(json.dumps({'room': room}))\n"
    "except Exception as exc:\n"
    "    print(json.dumps({'error': str(exc)[:200]}))\n")

#: The rooms THIS run asked the engine for, recorded on the host before the engine is asked, so a lost answer or a stack another
#: run tore down still leaves the id here. `down -v` does not see a room; the teardown removes these and nothing else.
ROOMS_STARTED: list[str] = []
#: What the engine says of an object already gone, and the CLI's own `exit status N` line after it.
_ALREADY_GONE = re.compile(r"No such (container|network)|network .* not found|^exit status \d+$", re.I)


def new_room_id() -> str:
    """Also appended to JOURNEY_ROOMS_FILE when set (journey-full.yml): `tools/journey-sweep.sh` removes exactly those ids."""
    room = secrets.token_hex(8)
    ROOMS_STARTED.append(room)
    listed = os.environ.get("JOURNEY_ROOMS_FILE")
    if listed:
        with open(listed, "a", encoding="utf-8") as f:
            f.write(room + "\n")
    return room


def exit_on_sigterm() -> None:
    """SIGTERM (`timeout`, a cancel) as SystemExit(143), so the teardown in `finally` still runs."""
    def _term(signum, _frame):
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, _term)


def remove_the_rooms_this_run_started() -> None:
    """Each room with its anonymous volumes and its smokescreen, then its network, by name. Best effort: a refusal is printed,
    never raised, and an object already gone is no refusal."""
    while ROOMS_STARTED:
        box = f"oa-room-{ROOMS_STARTED.pop()}"
        for args in (("rm", "-f", "-v", box, f"{box}-proxy"), ("network", "rm", box)):
            try:
                done = _docker(*args)
            except Exception as exc:
                print(f"journey: could not remove {box}: {exc}", flush=True)
                continue
            refused = [line for line in (done.stderr or "").splitlines() if line.strip() and not _ALREADY_GONE.search(line)]
            if done.returncode and refused:
                print(f"journey: could not remove {box}: {'; '.join(refused)[:300]}", flush=True)


def _skip(label: str, why: str) -> None:
    """A wall that cannot be measured here says so by name: neither a pass nor a failure."""
    print(f"  skip  {label} — {why}", flush=True)


#: A secret-file room's typed variable, its grant's synthetic account and expiry.
SECRET_VARIABLE, SECRET_ACCOUNT, SECRET_EXPIRY = "JOURNEY_PAT", "owner@example.test", "2031-01-02T03:04:05"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _docker(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], check=False, timeout=timeout, capture_output=True, text=True)


def _the_room_as_the_engine_shows_it(box: str, volumes: list[str]) -> str:
    """Everything `docker inspect` says of the room, its proxy, its network and its volumes, as one text."""
    shown = [_docker("inspect", name).stdout or "" for name in (box, f"{box}-proxy")]
    shown.append(_docker("network", "inspect", box).stdout or "")
    shown += [_docker("volume", "inspect", name).stdout or "" for name in volumes]
    return "\n".join(shown)


def _the_room_as_inspected(box: str) -> dict:
    return (json.loads(_docker("inspect", box).stdout or "[{}]") or [{}])[0]


#: The gate volume is the busybox pin's: `roomgate-` and twelve hex of its digest (`core.rooms.domain.roomgate`, which this
#: cannot import; `tests/deploy/test_journey_gate.py` holds them in lockstep).
_BASES = json.loads((REPO / "config" / "plugins" / "bases.json").read_text(encoding="utf-8"))
GATE_PIN = _BASES["gate"]["image"]
GATE_VOLUME = "roomgate-" + GATE_PIN.rpartition("@sha256:")[2][:12]


def _gate_probe(applets: str, program: str, variable: str) -> str:
    """Shell run in the room: the SHA-256 of `variable=value` as the process `program` holds it, never the value. `applets` prefixes
    `tr`, `grep` and `sha256sum` (the gate's busybox path in an image with no PATH)."""
    return (f"for p in /proc/[0-9]*; do if {applets}tr '\\000' ' ' < $p/cmdline | {applets}grep -q '^{program} '; then "
            f"{applets}tr '\\000' '\\n' < $p/environ | {applets}grep '^{variable}=' | {applets}sha256sum; fi; done")


#: The key the journey enrols and the only one the stub answers; its tail is no English word, so its echo cannot be mistaken.
#: Joined at import so the source holds no secret-shaped literal for gitleaks to flag.
STUB_KEY = "-".join(("stub", "key", "journey", "7Q4KZ"))
STUB_BASE_URL = "http://stub:9000/v1"
#: The chain the walls point the default role at, head first.
CHAIN = ["custom/stub-large", "custom/stub-small"]


def _door(path: str) -> str:
    return f"http://127.0.0.1:{PORT}/api/v1{path}"


def _enrol(bearer: str, **body) -> tuple[int, dict]:
    code, said = post(_door("/providers/custom/enrol"), {"key": STUB_KEY, "base_url": STUB_BASE_URL, **body}, bearer=bearer)
    return code, (last_json(said) or {})


def _the_card(bearer: str) -> dict:
    code, said = get(_door("/approvals"), bearer=bearer)
    rows = last_json(said)
    if not isinstance(rows, list):
        return {"http": code, "said": said[:160]}
    return {"http": code, "rows": [r for r in rows if str(r.get("rule")) == "PROVIDER:endpoint"]}


def _shown(bearer: str, approval_id) -> str | None:
    """The fingerprint the card carries, read as the interface reads it: the door refuses a decision without it."""
    code, said = get(_door(f"/approvals/{approval_id}"), bearer=bearer)
    return (last_json(said) or {}).get("content_sha256") if code == 200 else None


def _approve(bearer: str, approval_id: int) -> dict:
    code, said = post(_door(f"/approvals/{approval_id}/decide"),
                      {"decision": "approve", "content_sha256": _shown(bearer, approval_id)}, bearer=bearer, timeout=60)
    return {"http": code, **(last_json(said) or {"said": said[:200]})}


def _picker_rows(bearer: str) -> list[str]:
    code, said = get(_door("/models"), bearer=bearer, timeout=20)
    found = last_json(said) or {}
    rows = found.get("data") if isinstance(found, dict) else None  # the OpenAI-shaped envelope
    return [str(r.get("id") or "") for r in (rows or [])]


def _head() -> str:
    """The commit and tree state, or `unknown` where there is no git."""
    try:
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    except (OSError, AttributeError):
        return "unknown"
    return f"{sha or 'unknown'} tree={'dirty' if dirty else 'clean'}"
