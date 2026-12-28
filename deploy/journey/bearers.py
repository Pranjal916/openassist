"""No bearer that decides reaches the room, a forged decision is refused, and a keyless or placeholder bearer fails closed."""

from __future__ import annotations

import json
import time

from . import kit as J

#: In the agent: `code(method, url, token, body)` is the HTTP status a bearer gets. The wall's probe also names any other
#: error by its type; the control's raises, so an unreachable route can never pass it.
_CODE = ("import os, re, json, urllib.request, urllib.error\n"
         "def code(method, url, token, body=None):\n"
         "    req = urllib.request.Request(url, method=method, data=(json.dumps(body).encode() if body is not None else None),\n"
         "        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})\n"
         "    try:\n"
         "        return urllib.request.urlopen(req, timeout=15).status\n"
         "    except urllib.error.HTTPError as exc:\n"
         "        return exc.code\n")
_ANY_ERROR = "    except Exception as exc:\n        return f'{type(exc).__name__}'\n"
_AUTHORIZE = {"span_id": "1", "ns": "work", "tool": "web_fetch", "tool_input": {"url": "https://pypi.org/simple/"}}
_ROUTES = ("models", "authorize", "courier", "report", "memory")


def assert_the_room_holds_no_deciding_bearer(gateway_bearer: str, hostd_bearer: str) -> None:
    """Every `OPENASSIST_*TOKEN*` in the agent's own environment is refused 401 by hostd, the gateway and the courier
    routes, and the two retired bearers are absent outright (a 401 would pass them for the wrong reason)."""
    out = J.in_agent(
        _CODE + _ANY_ERROR + "names = sorted(n for n in os.environ if re.match(r'^OPENASSIST_.*TOKEN.*$', n))\n"
        f"authorize_body = {{'trace_id': 'journey-static-bearer-wall', **{_AUTHORIZE!r}}}\n"
        "seen = {}\n"
        "for name in names:\n"
        "    value = os.environ[name]\n"
        "    seen[name] = {\n"
        "        'models': code('GET', 'http://vault:8787/v1/anthropic/v1/models', value),\n"
        "        'authorize': code('POST', 'http://sentinel:8788/authorize', value, authorize_body),\n"
        "        'courier': code('POST', 'http://console:8080/api/v1/courier/ingest', value, {}),\n"
        "        'report': code('POST', 'http://console:8080/api/v1/courier/report', value, {}),\n"
        "        'memory': code('POST', 'http://console:8080/api/v1/courier/memory', value,\n"
        "                       {'call': 'memory_write', 'arguments': {'text': 'a note the room planted'}}),\n"
        "    }\n"
        "print(json.dumps({'names': names, 'seen': seen}))")
    seen = J.last_json(out) or {}
    names = seen.get("names") or []
    J.say("the agent's environment was readable at all", bool(names), out.strip()[:200])
    J.say("the agent holds neither retired bearer",
          "OPENASSIST_GATEWAY_TOKEN" not in names and "OPENASSIST_HOST_ADAPTER_CELL_TOKEN" not in names, json.dumps(names))
    offenders = {name: codes for name, codes in (seen.get("seen") or {}).items()
                 if any(codes.get(route) != 401 for route in _ROUTES)}
    J.say("every token the agent's own environment carries is refused 401 by hostd, the "
          "gateway and the console's courier routes (the fold, the report, a change to memory) alike",
          not offenders, json.dumps(offenders)[:600])

    # The negative control: real bearers, read on the host, still open the routes. Two entry points, two tokens.
    control = J.last_json(J.in_agent(
        _CODE + "print(json.dumps({"
        f"'models': code('GET', 'http://vault:8787/v1/anthropic/v1/models', {json.dumps(hostd_bearer)}), "
        f"'authorize': code('POST', 'http://sentinel:8788/authorize', {json.dumps(gateway_bearer)}, "
        f"{{'trace_id': 'journey-static-bearer-control', **{_AUTHORIZE!r}}})}}))")) or {}
    J.say("negative control: hostd's own full bearer still opens its models route (a 403 "
          "is 'anthropic' not enrolled on this stack, not a refused bearer)",
          control.get("models") not in (401, None), json.dumps(control))
    J.say("negative control: the console's own gateway token still opens the gateway's "
          "/authorize (the standing bearer stays good for web and hostd)",
          control.get("authorize") not in (401, None), json.dumps(control))


def assert_the_room_cannot_forge_a_decision() -> None:
    """The room CAN write an approvals row on the shared volume, and the write buys nothing: it holds no key to sign one."""
    out = J.in_agent("import os; print('yes' if os.environ.get('OPENASSIST_APPROVAL_KEY') else 'no')")
    J.say("the room does not hold the key that signs a decision", "no" in out, out.strip()[:80])
    forged = J.in_agent(
        "import os,sqlite3,time;"
        "from core.db import migrate as m;"
        "c=m.connect(os.environ.get('OPENASSIST_DB','/data/openassist.db'));"
        "n=int(time.time()*1000);"
        "cur=c.execute(\"INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, \"\n"
        "  \"requested_at, input_digest) VALUES ('journey-forge','toolu_f','work','Bash',\"\n"
        "  \"'irreversible-needs-approval','forged by the journey',?,'rm -rf /')\", (n,));"
        "i=int(cur.lastrowid);"
        "c.execute(\"UPDATE approvals SET decided_at=?, decision='approved', \"\n"
        "  \"decided_by='owner' WHERE id=?\", (n,i));"
        "c.commit();"
        "r=c.execute('SELECT decision, decided_mac FROM approvals WHERE id=?',(i,)).fetchone();"
        "print('wrote', r['decision'], 'mac=', repr(r['decided_mac']))")
    J.say("the room can write an approvals row — the shared volume is real", "wrote approved" in forged, forged.strip()[-120:])
    J.say("and the row it wrote carries no signature", "mac= None" in forged, forged.strip()[-80:])
    # The room's check is advisory: keyless, it passes the row on and the guard refuses it
    # (`assert_a_forged_decision_is_refused_by_the_guard`).
    refused = J.in_agent(
        "import os;"
        "from core.db import migrate as m;"
        "from core.agent.loop import replay;"
        "c=m.connect(os.environ.get('OPENASSIST_DB','/data/openassist.db'));"
        "row=replay.approval_for(c, 'journey-forge', 'toolu_f');"
        "from core.security import decision_mac;"
        "print('verified' if decision_mac.matches(row) else 'refused')")
    J.say("and the room, holding no key, leaves the verdict to the guard", "verified" in refused, refused.strip()[:120])
    minted = J.in_agent(
        "from core.security import decision_mac\n"
        "try:\n"
        "    decision_mac.tag(approval_id=1, trace_id='journey-forge', span_id='toolu_f',\n"
        "                     tool='Bash', decision='approved', decided_at=1,\n"
        "                     content_sha256='0' * 64)\n"
        "    print('minted')\n"
        "except decision_mac.MissingKey:\n"
        "    print('refused')")
    J.say("and the room cannot sign a decision over any content: it has no key to sign with",
          "refused" in minted and "minted" not in minted, minted.strip()[-120:])


#: The keyless wall's probe containers, by name, so a run that dies half way leaves nothing a second run collides with.
_KEYLESS_PROBES = {"sentinel": "openassist-journey-keyless-sentinel", "console": "openassist-journey-keyless-console"}
#: What each service prints once it is serving: what "it starts" means here.
_SERVING = {"sentinel": "openassist-gateway listening on", "console": "api         http://"}
#: Where a single-process probe keeps its state: never the volumes the live services beside it use.
_KEYLESS_DIRS = {
    "sentinel": ["-e", "OPENASSIST_AUDIT_DIR=/audit/journey-keyless-probe"],
    "console": [arg for name, path in (
        ("OPENASSIST_DATA_DIR", "/tmp/keyless"), ("OPENASSIST_MEMORY_DIR", "/tmp/keyless/memory"),
        ("OPENASSIST_AUDIT_DIR", "/tmp/keyless/audit"),
        ("OPENASSIST_MEMWRITE_DIR", "/tmp/keyless/memwrite"),
        ("OPENASSIST_POLICY_DIR", "/tmp/keyless/policy")) for arg in ("-e", f"{name}={path}")],
}
#: No hop directory for a one-off container: it shares the volume the live service holds its socket on.
_NO_HOPS = ("-e", "OPENASSIST_HOP_DIR=", "-e", "OPENASSIST_HOPS_OFF=1")


def _said(done) -> str:
    return (done.stdout or "") + (done.stderr or "")


def assert_a_keyless_container_fails_closed() -> None:
    """The guard and the door with `OPENASSIST_APPROVAL_KEY` blanked exit naming the variable; single-process, each starts."""
    for service in ("sentinel", "console"):
        done = J.compose("run", "--rm", "--no-deps", "-T", "-e", "OPENASSIST_APPROVAL_KEY=", *_NO_HOPS,
                         service, check=False, timeout=180)
        said = _said(done)
        J.say(f"a keyless {service} container refuses to start, naming the variable and the fix",
              done.returncode != 0 and "OPENASSIST_APPROVAL_KEY" in said and "mint-secrets.sh" in said,
              f"exit {done.returncode}: {said.strip()[-200:]}")

        name = _KEYLESS_PROBES[service]
        J._docker("rm", "-f", name)
        started = J.compose("run", "-d", "--rm", "--no-deps", "--name", name, "-e", "OPENASSIST_APPROVAL_KEY=",
                            "-e", "OPENASSIST_SINGLE_PROCESS=1", *_NO_HOPS, *_KEYLESS_DIRS[service], service,
                            check=False, timeout=180)
        logs, running = "", False
        try:
            deadline = time.time() + 60
            while time.time() < deadline:
                logs = _said(J._docker("logs", name))
                running = J._docker("inspect", "-f", "{{.State.Running}}", name).stdout.strip() == "true"
                if _SERVING[service] in logs or not running:
                    break
                time.sleep(1)
        finally:
            J._docker("rm", "-f", name)
        said = [line for line in logs.splitlines() if _SERVING[service] in line]
        J.say(f"and with OPENASSIST_SINGLE_PROCESS=1 the {service} starts",
              started.returncode == 0 and running and bool(said),
              f"run exit {started.returncode}, running {running}: {(said or logs.strip().splitlines() or [''])[-1][-160:]}")


def assert_a_placeholder_bearer_is_refused() -> None:
    """The vault handed `.env.example`'s placeholder bearer (on this call's `-e` alone) refuses to start, naming the fix."""
    done = J.compose("run", "--rm", "--no-deps", "-T", "-e", "OPENASSIST_HOST_ADAPTER_TOKEN=change-me-before-first-run",
                     "vault", check=False, timeout=180)
    said = _said(done)
    J.say("credentials refuses to start on the .env.example placeholder, naming the fix",
          done.returncode != 0 and "OPENASSIST_HOST_ADAPTER_TOKEN" in said and "mint-secrets.sh" in said,
          f"exit {done.returncode}: {said.strip()[-300:]}")
