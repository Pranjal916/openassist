"""The owner's Google consent through the console's callback, and a scheduled job under a capability."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from . import kit as J
from . import chat as C


def _browser_at_google(consent_url: str) -> tuple[int, str]:
    """The browser at the consent screen, asked from the console (the fake Google publishes no port): status and Location."""
    said = J.in_console(
        "import urllib.error, urllib.request\n"
        "class Stay(urllib.request.HTTPRedirectHandler):\n"
        "    redirect_request = lambda *a, **k: None\n"
        "try:\n"
        f"    urllib.request.build_opener(Stay).open({consent_url!r}, timeout=15)\n"
        "except urllib.error.HTTPError as e:\n"
        "    print(e.code, e.headers.get('Location', ''))\n")
    code, _, location = (said.strip().splitlines() or [""])[-1].partition(" ")
    return (int(code) if code.isdigit() else 0), location


def _where_the_strings_are(strings: list[str]) -> list[str]:
    """Where `strings` are: any container's environment, any service's log, or a file (`-a`: a database is binary).
    Names the place, never the value."""
    found = []
    ids = J.compose("ps", "-a", "-q", check=False).stdout.split()
    if not ids:
        return ["no containers to search"]
    env = subprocess.run(["docker", "inspect", "--format", "{{.Name}} {{json .Config.Env}}", *ids],
                         capture_output=True, text=True, check=False).stdout
    found += [f"environment of {line.split()[0]}" for line in env.splitlines() if any(s in line for s in strings)]
    logs = J.compose("logs", "--no-color", check=False, timeout=300)
    found += [f"log of {line.split('|')[0].strip()}" for line in (logs.stdout or "").splitlines()
              if any(s in line for s in strings)]
    for service in ("console", "agent", "runner", "vault", "stub"):
        # A search that cannot run finds nothing, which reads as a pass: prove grep works first.
        control = J.compose("exec", "-T", service, "grep", "-c", "root:x:0:0", "/etc/passwd", check=False)
        if control.stdout.strip() != "1":
            found.append(f"{service}: the search could not run")
            continue
        done = J.compose("exec", "-T", service, "grep", "-rlaF", "-D", "skip", "-f", "-", "/",
                       *[f"--exclude-dir={d}" for d in ("proc", "sys", "dev", "usr")],
                       check=False, timeout=300, stdin_text="\n".join(strings))
        found += [f"{service}:{path}" for path in (done.stdout or "").split()]
    return found


def assert_the_consent_flow_completes_through_the_consoles_callback(bearer: str) -> None:
    """The owner's Google consent against the fake Google (the stub refuses a token request naming another `redirect_uri`):
    the browser reaches the console and never hostd, and the tokens end in hostd's vault and nowhere else."""
    door = f"http://127.0.0.1:{J.PORT}"
    callback = f"{door}/api/v1/connect/callback"
    issued = J.stub_says("/google/_issued")
    code, said = J.post(f"{door}/api/v1/connect/client", {
        "vendor": "Google", "client_id": issued.get("client_id", ""),
        "client_secret": issued.get("client_secret", "")}, bearer=bearer)
    J.say("the owner hands the door a Google client", code == 200 and bool(issued), said[:160])

    code, said = J.post(f"{door}/api/v1/connect/google/start", {}, bearer=bearer)
    consent = (J.last_json(said) or {}).get("url", "")
    asked = urllib.parse.parse_qs(urllib.parse.urlsplit(consent).query)
    J.say("the consent URL is the fake Google's, and names the console's published origin as the way back",
          consent.startswith("http://stub:9000/google/o/oauth2/v2/auth?") and asked.get("redirect_uri") == [callback], consent[:80])

    status, location = _browser_at_google(consent)
    J.say("the consent screen sends the browser to the console's callback with a code and the state",
        status == 302 and location.startswith(callback + "?"), f"{status} {location[:60]}")
    auth_code = (urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("code") or [""])[0]

    # THE BROWSER'S LEG: no bearer, no cookie, a navigation from another site.
    code, page, _ = J.call(location)
    J.say("the console answers the browser's return with hostd's page: connected",
        code == 200 and "google is connected" in page and auth_code not in page, f"{code} {page[:80]!r}")
    J.say("the same return, replayed, is refused", J.call(location)[0] == 401)

    held = J.last_json(J.in_vault(
        "import json\n"
        "from hostd.routes import connectors\n"
        "bundle = connectors.read_token('google') or {}\n"
        f"print(json.dumps({{'refresh': bundle.get('refresh_token') == {issued.get('refresh_token')!r},\n"
        f"                  'access': bundle.get('access_token') == {issued.get('access_token')!r}}}))\n")) or {}
    J.say("the tokens Google issued are in hostd's vault", bool(held.get("refresh") and held.get("access")))
    code, said = J.get(f"{door}/api/v1/connect/status", bearer=bearer)
    google = next((i for i in (J.last_json(said) or {}).get("items", []) if i.get("slug") == "google"), {})
    live = google.get("live") or {}
    J.say("the door reports it connected, as the account Google named",
          live.get("connected") is True and live.get("account") == issued.get("account"), f"{code} {live or said[:200]}")

    where = _where_the_strings_are([issued["refresh_token"], issued["access_token"], auth_code])
    # The vault's own files are in the search: it keeps the credential encrypted, so they hold neither.
    J.say("neither token nor the authorization code is in any environment, log or file", not where, "; ".join(where[:4]))

    code, said = J.post(f"{door}/api/v1/connect/google/disconnect?acknowledge=true", {}, bearer=bearer)
    forgot = J.post(f"{door}/api/v1/connect/client", {"vendor": "Google", "forget": True}, bearer=bearer)
    J.say("the wall leaves the stack as it found it", code == 200 and forgot[0] == 200, said[:120])


def assert_a_scheduled_job_reaches_hostd_under_a_capability(bearer: str) -> None:
    """A run-now'd authored task reaches hostd under a capability the clock mints (`by` is `turn:<trace>` in the vault's
    trail), never a standing bearer. Against the keyed stub, re-enrolled free (a keyless local model never reads the vault).
    Polled by the pressed occurrence's own id: the same tick records a separate, later `skipped` row for the job's due time
    (`tests/scheduler/test_daemon.py`). The control: the trail also holds rows attributed some other way."""
    dropped = J.last_json(C._delete_provider(bearer)) or {}
    code, out = J._enrol(bearer, free=True)
    approval_id = out.get("approval")
    J.say("the stub endpoint is re-enrolled, declared free, for the scheduled job to spend", code == 200 and isinstance(approval_id, int),
          f"HTTP {code}: {json.dumps(out)[:180]} (dropped {json.dumps(dropped)[:120]})")
    if not isinstance(approval_id, int):
        return
    decided = J._approve(bearer, approval_id)
    granted = str(decided.get("output") or "")
    J.say("approving it grants the endpoint and declares it free again",
          "answers at http://stub:9000/v1" in granted and "declared it free" in granted, granted[:200])
    code, said, _ = J.call(J._door("/settings"), method="PUT", bearer=bearer, body={"values": {"models.chain": J.CHAIN}})
    J.say("the default chain is pointed at the stub provider for the scheduled job",
          code == 200 and (J.last_json(said) or {}).get("saved", {}).get("models.chain") == J.CHAIN, f"HTTP {code}: {said[:160]}")

    name = "journey_scheduled_capability_check"
    # `allow_cloud`: the stub is not on-machine, so a contained task is refused before a model is asked.
    schedule = f"http://127.0.0.1:{J.PORT}/api/v1/schedule"
    code, said = J.post(f"{schedule}/tasks", {"name": name, "task": "Reply with the single word: ok", "every": "day",
                                              "at": "03:33", "tz": "UTC", "allow_cloud": True}, bearer=bearer)
    J.say("an authored task (no handler) is written", code == 201, f"HTTP {code}: {said[:160]}")
    if code != 201:
        return
    try:
        code, said = J.call(f"{schedule}/jobs/{name}/enabled", method="PUT", body={"enabled": True}, bearer=bearer)[:2]
        J.say("the task is switched on", code == 200, f"HTTP {code}: {said[:160]}")
        code, said = J.post(f"{schedule}/jobs/{name}/run", {}, bearer=bearer)
        J.say("run-now queues the occurrence", code == 200, f"HTTP {code}: {said[:160]}")
        if code != 200:
            return
        pressed_id = (json.loads(said) or {}).get("occurrence")
        J.say("run-now answers with the occurrence's own id", isinstance(pressed_id, int), said[:160])
        if not isinstance(pressed_id, int):
            return

        # Off the queue (an occurrence has no live subscriber), by id.
        deadline = time.time() + 60
        row = {}
        while time.time() < deadline:
            row = J.last_json(J.in_console(
                "import json\nfrom core.db import migrate as m\nc = m.connect()\n"
                f"r = c.execute(\"SELECT status, trace_id, reason FROM job_runs WHERE id = {pressed_id}\").fetchone()\n"
                "print(json.dumps(dict(r) if r else {}))")) or {}
            if row.get("status") and row["status"] not in ("queued", "running"):
                break
            time.sleep(2)
        # `ok` specifically: `skipped`, `deferred` and `needs_approval` never reached `execute_task`.
        J.say("the pressed occurrence settles ok, under a capability-run trace",
              row.get("status") == "ok" and bool(row.get("trace_id")), f"{json.dumps(row)} reason={row.get('reason')!r}")
        trace_id = str(row.get("trace_id") or "")
        # Read inside the vault, the one container that mounts `/secrets`.
        trail = J.last_json(J.in_vault(
            "import json, re\n"
            f"trace = {trace_id!r}\n"
            "lines = open('/secrets/vault.jsonl', encoding='utf-8').read().splitlines()\n"
            "rows = [json.loads(l) for l in lines if l.strip()]\n"
            "mine = [r for r in rows if trace and re.match("
            "r'turn:(svc|job|task):[^:]+:' + re.escape(trace.removeprefix('task-leg:')[:8]) + ':', str(r.get('by') or ''))]\n"
            "other = [r for r in rows if str(r.get('by') or '').split(':', 1)[0] "
            "not in ('turn',)]\n"
            "print(json.dumps({'mine': mine[-5:], 'other_count': len(other)}))")) or {}
        mine = trail.get("mine") or []
        J.say("the vault audit row for this occurrence's own reads is attributed turn:<trace>",
              bool(trace_id) and bool(mine) and all(C._turn_by(trace_id).match(str(r.get("by") or "")) for r in mine),
              json.dumps(mine)[:300])
        J.say("negative control: the trail is not every row attributed turn: — other "
            "callers (full:, public:) are still in it",
            (trail.get("other_count") or 0) > 0, json.dumps(trail.get("other_count")))
    finally:
        code, said = J.call(f"{schedule}/tasks/{name}", method="DELETE", bearer=bearer)[:2]
        J.say("the probe task is removed again", code == 200, f"HTTP {code}: {said[:160]}")
        J.call(J._door("/settings/models.chain"), method="DELETE", bearer=bearer)
