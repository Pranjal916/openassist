"""Before any write: the project is not the owner's, and the door on the port is this run's. Both exit rather than record."""

from __future__ import annotations

import json
import subprocess

from . import kit as J


def assert_the_project_is_not_the_real_one() -> None:
    """The run ends in `down -v`: against `openassist` that destroys the vault's only master key, so this exits."""
    # Asked WITHOUT `-p`: `compose()` injects it and it outranks the file's `name:`, so only a bare ask can tell
    # what every other command here defaults to. An unmeasurable default is a refusal, never a pass.
    asking = J.journey_env()
    asking.pop("OPENASSIST_PROJECT", None)
    asking.pop("COMPOSE_PROJECT_NAME", None)
    bare = subprocess.run(["docker", "compose", "config", "--format", "json"],
                          cwd=J.REPO, check=False, capture_output=True, text=True, timeout=120, env=asking)
    try:
        default_name = json.loads(bare.stdout or "{}").get("name", "")
    except ValueError:
        default_name = ""
    if bare.returncode != 0 or not default_name:
        raise SystemExit(f"journey: refusing to run. Could not resolve what these compose files default to with no project "
                         f"named (exit {bare.returncode}): {(bare.stderr or '').strip()[:200]}. This script ends in `down -v`.")
    if J.PROJECT == default_name:
        raise SystemExit(f"journey: refusing to run. With no project named these compose files resolve to {default_name!r}, "
                         f"and this script's own project is the same name — so its closing `down -v` would destroy that "
                         f"stack's volumes, the vault among them.")
    J.say("the journey's project is not the one these files default to",
          True, f"{J.PROJECT!r} against a default of {default_name!r}")
    # A regression guard: it fires only if `compose()` stops injecting `-p`.
    name = json.loads(J.compose("config", "--format", "json").stdout).get("name", "")
    if name != J.PROJECT:
        raise SystemExit(f"journey: refusing to run. The resolved compose project is {name!r} and this script ends in "
                         f"`down -v`. It must be {J.PROJECT!r}.")
    J.say("and the project it will actually use is its own", True, name)


def assert_the_door_on_this_port_is_ours(bearer: str) -> None:
    """A port is no identity: the door must name itself `journey` (`OPENASSIST_INSTANCE`) before anything is written to it."""
    code, said = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/health", bearer=bearer)
    named = (J.last_json(said) or {}).get("instance")
    if code != 200 or named != "journey":
        raise SystemExit(f"journey: refusing to run. The door on 127.0.0.1:{J.PORT} answered HTTP {code} and calls itself "
                         f"{named!r}; this script mutates and resets whatever is there, and it must be the journey's own stack.")
    J.say("the door on this port is the journey's own", True, named)


def assert_one_published_port() -> None:
    """Exactly one HostPort across every service, on loopback, and it is the door."""
    published: list[tuple[str, str, str]] = []
    for container in J.compose("ps", "-q").stdout.split():
        info = subprocess.run(["docker", "inspect", container, "--format",
                               '{{index .Config.Labels "com.docker.compose.service"}}|{{json .NetworkSettings.Ports}}'],
                              capture_output=True, text=True, check=True).stdout.strip()
        service, _, ports_json = info.partition("|")
        published += [(service, b.get("HostIp", ""), b.get("HostPort", ""))
                      for bindings in (json.loads(ports_json) or {}).values() for b in bindings or []]
    J.say("exactly one service publishes a port", len(published) == 1, str(published))
    if len(published) == 1:
        service, host_ip, host_port = published[0]
        J.say("the published port is the door", service == "console", service)
        J.say("it is bound to loopback", host_ip == "127.0.0.1", host_ip)
        J.say("it is the expected port", host_port == str(J.PORT), host_port)


def assert_the_door_answers(bearer: str) -> None:
    status, body = J.get(f"http://127.0.0.1:{J.PORT}/api/v1/health")
    J.say("the door answers from the host", status == 200, f"HTTP {status}")
    if status != 200:
        return
    health = json.loads(body)
    J.say("it reports a stamped build, not 'unknown'",
          health.get("version") not in ("", None, "unknown"), str(health.get("version")))
    J.say("it reports a migrated schema", int(health.get("schema_version") or 0) > 0, str(health.get("schema_version")))
    J.say("its database is on the state volume", str(health.get("db", "")).startswith("/data/"), str(health.get("db")))
    # The live half of `tests/api/test_health_boundary.py`: `status` follows every hop, `ready` the first two.
    J.say("it says ok and ready because the sentinel and the vault answer it, and it names the agent, the runner, the rooms and the channels service as answering too",
          health.get("status") == "ok" and health.get("ready") is True
          and health.get("reachable") == {"sentinel": True, "vault": True, "agent": True, "runner": True, "rooms": True,
                                          "channels": True},
          f"{health.get('status')}, ready {health.get('ready')}: {health.get('reachable')}")
