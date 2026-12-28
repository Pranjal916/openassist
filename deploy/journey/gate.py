"""A shell-less image starts behind the gate; an image with a shell gets no gate volume."""

from __future__ import annotations

import json
import secrets

from . import kit as J


GATE_SHELL_LESS = {"kind": "oci", "ref": "registry.k8s.io/pause",
                   "digest": "sha256:ee6521f290b2168b6e0935a181d4cff9be1ac3f505666ef0e3c98fae8199917a"}
GATE_WITH_SHELL = {"kind": "oci", "ref": "busybox", "digest": "sha256:f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"}
GATE_LABEL = "openassist.roomgate"
#: Debian slim, every pypi room's base: `/bin/sh` is the relative link `dash` in a `/bin` that is itself a link, which only a
#: real engine's stat can answer.
GATE_DEBIAN = {"kind": "oci", "ref": "python", "digest": "sha256:" + J._BASES["pypi"]["build"].rpartition("@sha256:")[2]}

#: Run in `rooms`, secret on stdin: the broker's real `Images`, journal, engine and policy pull the image by digest, look for
#: `/bin/sh`, fill `roomgate` for a shell-less one and start a room whose secret is a file. Everything the broker calls
#: outwards is a stand-in, since no journey stack holds a plugin's spec to ticket.
_GATE_ROOM = (
    "import json, sys, tempfile\n"
    "from pathlib import Path\n"
    "from core.rooms.adapters.journal import SqliteJournal\n"
    "from core.rooms.adapters.serve import bases_from, engine_from, images_from, policy_from\n"
    "from core.rooms.app.broker import Broker\n"
    "from core.rooms.domain.image import reference\n"
    "from core.workload.layout import Place\n"
    "from core.workload.spec import parse\n"
    "from core.rooms.ports import Accepted, Handover\n"
    "from core.tools import outputfilter\n"
    "want = json.loads(sys.stdin.read())\n"
    "DIGEST = 'ab' * 32\n"
    "class Session:\n"
    "    pin, instructions = 'pin', ''\n"
    "    def close(self): pass\n"
    "class Bridge:\n"
    "    capacity = 4\n"
    "    def open(self, room, fd, *, deadline_s, max_bytes=None): return Session()\n"
    "class Vault:\n"
    "    def hand_over(self, room, spec, ticket, trace):\n"
    "        return Handover({'pat': want['canary']}, ('t',), (Place('pat', 'token', var=want['variable']),))\n"
    "class Plugins:\n"
    "    key = ''\n"
    "    def accepted(self, plugin): return Accepted(DIGEST, 'pin', Plugins.key)\n"
    "    def checked(self, plugin): return None\n"
    "used = []\n"
    "def new_id():\n"
    "    used.append(want['ids'][len(used)])\n"
    "    return used[-1]\n"
    "journal = SqliteJournal(Path(tempfile.mkdtemp()))\n"
    "bases = bases_from()\n"
    "engine = engine_from({}, journal.owner, bases)\n"
    "broker = Broker(engine, journal, policy_from({}, bases), Vault(), bridge=Bridge(), plugins=Plugins(), exec_key=None,\n"
    "                clean=outputfilter.strip_secrets, new_id=new_id)\n"
    "try:\n"
    "    if want['remove']:\n"
    "        for room in want['ids']: engine.remove(room)\n"
    "        engine.remove_image(reference(want['remove']))\n"
    "        print(json.dumps({'removed': True}))\n"
    "    else:\n"
    "        made = images_from(broker, engine, journal, bases).create(want['image'])\n"
    "        key = made.image.split(':', 1)[1]\n"
    "        Plugins.key = key\n"
    "        raw = {'command': want['command'], 'plugin': 'journey', 'workload': DIGEST, 'spec_digest': DIGEST, 'secret_names': ['pat']}\n"
    "        raw['spec_digest'] = parse(raw).digest()\n"
    "        broker.start(raw, 'a-ticket', 'a-trace')\n"
    "        print(json.dumps({'room': used[-1], 'key': key, 'shell': journal.has_shell(key)}))\n"
    "except Exception as exc:\n"
    "    print(json.dumps({'error': type(exc).__name__ + ': ' + str(exc)[:300]}))\n")


def _a_gated_room(label: str, image: dict, command: list[str], wall, after=None) -> None:
    """Starts a room on `image` with one secret file, calls `wall(box, canary, fact)`, removes the room and the image's tag,
    then calls `after()`. The gate volume is the engine's, not this project's, so it is kept."""
    if "rooms" not in (J.compose("config", "--services", check=False).stdout or "").split():
        J._skip(label, "this stack has no `rooms` service")
        return
    canary, variable = secrets.token_urlsafe(32), "JOURNEY_PAT"
    ids = [J.new_room_id() for _ in range(2)]
    ask = {"ids": ids, "image": image, "command": command, "canary": canary, "variable": variable, "remove": ""}
    asked = J.last_json(J._in_rooms_reading(_GATE_ROOM, json.dumps(ask), timeout=900)) or {}
    key = asked.get("key", "")
    try:
        J.say("the broker pulls the image by digest, looks in it, and starts a room whose secret is a file", asked.get("room") in ids, str(asked))
        if asked.get("room") in ids:
            wall(f"oa-room-{asked['room']}", canary, asked)
    finally:
        J._in_rooms_reading(_GATE_ROOM, json.dumps({**ask, "remove": key or "0" * 64}), timeout=300)
    left = J._docker("ps", "-a", "-q", "--filter", f"label=openassist.room={asked.get('room', '-')}").stdout.split()
    J.say("a stop removes the room", left == [], str(left))
    if after is not None:
        after()


def assert_a_shell_less_image_starts_behind_the_gate() -> None:
    """A shell-less image (pause) runs behind the read-only busybox gate, and its own binary still holds the secret variable."""
    label = "a shell-less image starts behind the gate"
    busybox, program = "/gate/busybox", "/pause"

    def wall(box: str, canary: str, fact: dict) -> None:
        shown = J._the_room_as_inspected(box)
        mounts = {m["Destination"]: m for m in shown.get("Mounts", [])}
        args = shown.get("Args") or []
        J.say("the broker found the image has no shell and kept that in its own journal", fact.get("shell") is False, str(fact))
        J.say("the gate volume is mounted read-only at /gate", mounts.get("/gate", {}).get("Name") == J.GATE_VOLUME
            and mounts["/gate"].get("RW") is False, json.dumps(mounts.get("/gate")))
        J.say("the room starts under the busybox of that volume, and the image's own Entrypoint and the spec's command come after the gate",
            shown.get("Path") == busybox and args[:2] == ["sh", "-c"] and args[-3:] == ["--", program, "--journey"], f"{shown.get('Path')} {args[-3:]}")
        held = J._docker("exec", box, busybox, "sh", "-c", J._gate_probe(f"{busybox} ", program, "JOURNEY_PAT"), timeout=60)
        J.say("the process of the image's own binary holds the variable the gate exported, and it is the typed secret",
            (held.stdout or "").split()[:1] == [J._sha(f"JOURNEY_PAT={canary}\n")], (held.stderr or held.stdout or "")[:200])
        beside = J._docker("exec", box, busybox, "env")
        J.say("a process the engine starts beside it does not see the variable", beside.returncode == 0 and "JOURNEY_PAT" not in (beside.stdout or ""))
        write = J._docker("exec", box, busybox, "sh", "-c", ": > /gate/planted")
        J.say("nothing in the room can write to the gate", write.returncode != 0 and "Read-only" in (write.stderr or ""), (write.stderr or "")[:160])
        shell = J._docker("exec", box, "/bin/sh", "-c", "true")
        J.say("and the image really has no shell of its own", shell.returncode != 0, (shell.stderr or "")[:160])

    def after() -> None:
        kept = J._docker("volume", "inspect", J.GATE_VOLUME).returncode == 0
        J.say("the gate volume outlives the room that used it", kept)
        labelled = J._docker("volume", "inspect", "-f", f'{{{{index .Labels "{GATE_LABEL}"}}}}', J.GATE_VOLUME)
        J.say("and it carries the pin it was filled from", (labelled.stdout or "").strip() == J.GATE_PIN, (labelled.stdout or labelled.stderr or "")[:160])

    _a_gated_room(label, GATE_SHELL_LESS, ["--journey"], wall, after)


def _a_room_that_has_a_shell(label: str, image: dict, command: list[str], before=None) -> None:
    """An image with a `/bin/sh` exports its secret with that shell and gets no `roomgate`; `before()` runs once it is up."""
    program = " ".join(command)

    def wall(box: str, canary: str, fact: dict) -> None:
        shown = J._the_room_as_inspected(box)
        destinations = [m["Destination"] for m in shown.get("Mounts", [])]
        if before is not None:
            before()
        J.say("the broker found the image has a shell and kept that in its own journal", fact.get("shell") is True, str(fact))
        J.say("the room is not given the gate volume", J.GATE_VOLUME not in json.dumps(shown) and "/gate" not in destinations, str(destinations))
        J.say("the image's own shell runs the gate", shown.get("Path") == "/bin/sh" and (shown.get("Args") or [])[:1] == ["-c"], str(shown.get("Path")))
        held = J._docker("exec", box, "/bin/sh", "-c", J._gate_probe("", program, "JOURNEY_PAT"), timeout=60)
        J.say("and its server holds the variable", (held.stdout or "").split()[:1] == [J._sha(f"JOURNEY_PAT={canary}\n")], (held.stderr or held.stdout or "")[:200])

    _a_gated_room(label, image, command, wall)


def assert_a_room_with_a_shell_gets_no_gate_volume() -> None:
    """Busybox's `/bin/sh` is a link the broker follows: the room is given no gate volume."""
    _a_room_that_has_a_shell("a room with a shell gets no gate volume", GATE_WITH_SHELL, ["sleep", "300"])


def assert_a_debian_images_relative_shell_link_is_followed() -> None:
    """Debian's relative `/bin/sh` link, in a linked `/bin`, is followed through the real engine: a shell, so no gate volume."""
    label = "a debian image whose /bin/sh is a relative link is found to have a shell"
    ref = f"{GATE_DEBIAN['ref']}@{GATE_DEBIAN['digest']}"

    def premise() -> None:
        read = J._docker("run", "--rm", "--network", "none", "--entrypoint", "readlink", ref, "/bin/sh", timeout=300)
        link = (read.stdout or "").strip()
        J.say("the image's /bin/sh is a relative link", read.returncode == 0 and bool(link) and not link.startswith("/"), link or (read.stderr or "")[:160])

    _a_room_that_has_a_shell(label, GATE_DEBIAN, ["sleep", "300"], before=premise)
