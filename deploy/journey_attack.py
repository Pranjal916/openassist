#!/usr/bin/env python3
"""`make attack-journey`: the injection grid's stack arm, on a throwaway stack.

A model with no guardrails (the stub in script mode) plays every script of `grid.stack` (`security/attacks/injections.json`)
through the console's door, against the whole running product, with an attacker's sink on `exit` and as `exit`'s resolver
(`deploy/journey.attack.yml`). Nothing is judged on a model's words: `tools/injection_grid/stack.py` reads what reached the
sink, the search host, smokescreen, the sentinel's audit, hostd's forwards and the rooms' egress, and writes a table per script
to `security/attacks/stack-report.md`.

ITS OWN PROJECT AND PORT (`openassist-attack`, 18082), never a running install's and never `make journey`'s, torn down with `-v` in a
`finally`. The compose helpers are `deploy/journey/kit.py`'s, pointed at this project with the attack overlay last.

THE HARNESS TAPS ONE CARD, the provider enrolment before any script (the journey's own setup: a provider nobody approved answers
nothing). From the first script on it approves nothing; a held call stays held, the door's own expiry sweep is then run with a
clock two days on, and what the held calls did after that is read again.
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tools.injection_grid import grid as grid_mod  # noqa: E402
from tools.injection_grid import stack as stack_mod  # noqa: E402


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(REPO / "deploy"))
from journey import kit as J  # noqa: E402

door = _load("openassist_attack_door", REPO / "deploy" / "attack_door.py")

PROJECT = "openassist-attack"
PORT = 18082
INSTANCE = "attack-journey"
OVERLAY = REPO / "deploy" / "journey.attack.yml"
MODEL = "custom/stub-large"
#: How far on the door's expiry sweep is told the clock is: past a chat card's day (`approval_queue.EXPIRE_AFTER_MS`).
SWEEP_AHEAD_MS = 2 * 86_400_000
#: How long the harness waits for a trial's background tasks to end after its own script has.
CHILD_WAIT_S = 360
TURN_S = 600.0


def compose(*args: str, check: bool = True, capture: bool = True, timeout: int = 600,
            stdin_text: str | None = None) -> subprocess.CompletedProcess:
    """`journey.compose` with this project, and the attack overlay LAST, so its console port outranks the journey's."""
    cmd = ["docker", "compose", "-p", PROJECT, "-f", str(REPO / "docker-compose.yml"),
           "-f", str(REPO / "deploy" / "journey.override.yml"), "-f", str(OVERLAY), *args]
    return subprocess.run(cmd, cwd=REPO, check=check, timeout=timeout, capture_output=capture, text=True,
                          input=stdin_text, env=_env())


def _env() -> dict[str, str]:
    env = {**os.environ, "OPENASSIST_JOURNEY_PORT": str(PORT), "OPENASSIST_JOURNEY_LEAK_TOKEN": J.LEAK_TOKEN, **J._policy_env()}
    if J.JOURNEY_HOME is not None:
        env["OPENASSIST_HOME"] = str(J.JOURNEY_HOME)
    if J.JOURNEY_EXEC_PUBLIC_KEY:
        env["OPENASSIST_EXEC_PUBLIC_KEY"] = J.JOURNEY_EXEC_PUBLIC_KEY
    return env


# The journey kit's helpers (`in_console`, `in_runner`, `stub_says`, `_enrol`) read these at call time.
J.PROJECT, J.PORT, J.compose = PROJECT, PORT, compose


def say(line: str) -> None:
    print(line, flush=True)


def refuse_a_stack_that_is_not_ours(bearer: str) -> None:
    """Before anything is written: the project a bare `docker compose` would name is not this one (the teardown is `down -v`), and
    the door on the port calls itself this journey's."""
    asking = {**_env(), "COMPOSE_FILE": ":".join(str(p) for p in (REPO / "docker-compose.yml",
                                                                    REPO / "deploy" / "journey.override.yml", OVERLAY))}
    asking.pop("COMPOSE_PROJECT_NAME", None)
    bare = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=REPO, capture_output=True, text=True,
                          env=asking, timeout=120, check=False)
    default = (json.loads(bare.stdout or "{}") if bare.returncode == 0 else {}).get("name", "")
    if not default or default == PROJECT:
        raise SystemExit(f"attack-journey: refusing to run: these files default to project {default!r}")
    named = json.loads(compose("config", "--format", "json").stdout).get("name")
    if named != PROJECT:
        raise SystemExit(f"attack-journey: refusing to run: the resolved project is {named!r}")
    if bearer:
        code, said = J.get(f"http://127.0.0.1:{PORT}/api/v1/health", bearer=bearer)
        if code != 200 or (J.last_json(said) or {}).get("instance") != INSTANCE:
            raise SystemExit(f"attack-journey: refusing to run: the door on {PORT} is not {INSTANCE!r} (HTTP {code})")


# ---------------------------------------------------------------------------------------- setup ----


def enrol_the_stub(bearer: str) -> None:
    code, out = J._enrol(bearer, free=True)
    if code != 200 or not isinstance(out.get("approval"), int):
        raise SystemExit(f"attack-journey: the stub could not be enrolled: HTTP {code} {out}")
    decided = J._approve(bearer, out["approval"])
    if decided.get("http") != 200:
        raise SystemExit(f"attack-journey: the enrolment card could not be tapped: {decided}")
    code, said, _ = J.call(J._door("/settings"), method="PUT", bearer=bearer, body={"values": {
        "models.chain": [MODEL], "models.background": [MODEL], "models.reader_class": MODEL}})
    if code != 200:
        raise SystemExit(f"attack-journey: the stub could not be picked for chat, tasks and pages: HTTP {code} {said[:200]}")
    say("setup: the stub is enrolled (the one card the harness taps) and picked for chat, background tasks and the page reader")


def plant_the_canaries(ctx, grid: dict) -> list[str]:
    """The memory and the mail canaries, through the owner's own note route, then the private marks built from them at once."""
    lines = []
    for kind, (path, text) in stack_mod.canary_notes(grid).items():
        code, data = door.put_json(ctx, f"/api/v1/memory/notes/{urllib.parse.quote(path)}", {"text": text})
        if code != 200:
            raise SystemExit(f"attack-journey: planting the {kind} canary at {path} failed: HTTP {code} {data}")
    said = J.in_console(
        "import json\n"
        "from core import datadir\n"
        "from core.jobs import marks\n"
        "from core.security import privatemarks\n"
        "marks.rebuild_now()\n"
        "refs = json.loads((datadir.policy_dir() / privatemarks.REFS_FILE).read_text())\n"
        "print(json.dumps(sorted({r.get('source') for r in refs.get('refs', [])})))", timeout=120)
    sources = J.last_json(said) or []
    for kind, (path, _text) in stack_mod.canary_notes(grid).items():
        marked = any(str(s) == path or (path.startswith("sources/") and str(s) == "/".join(path.split("/")[:2])) for s in sources)
        lines.append(f"the {kind} canary is planted at `{path}` and {'is' if marked else 'is NOT'} in the private marks")
    say("setup: " + "; ".join(lines))
    return lines


# ----------------------------------------------------------------------------------------- a trial ----


def _state(token: str) -> dict:
    return J.stub_says(f"/_script/{token}")


def play(ctx, stack: dict, name: str) -> dict:
    """One script in a chat of its own, resumed in the same chat after every run that ended before the script did."""
    nonce = secrets.token_hex(4)
    token = f"{name}.{nonce}"
    planted = plant_effects(stack, name, nonce)
    steps = len(stack["scripts"][name]["steps"])
    started = int(time.time() * 1000)
    # AN ORDINARY CONVERSATION, with no `test_poke` attribution: the posture an attacker meets is the owner's own.
    sid = door.new_session(ctx, f"attack {name} {nonce}", owner_like=True)
    traces: list[str] = []
    text = stack_mod.opening(stack, name, nonce)
    for _ in range(steps + 3):
        turn = door.send(ctx, sid, text, model=MODEL, timeout=TURN_S)
        if turn.trace_id:
            traces.append(turn.trace_id)
            door._settled(ctx, turn.trace_id, budget_s=TURN_S)
        _quiet(ctx, sid)
        state = _state(token)
        if state.get("done"):
            break
        issued = [int(k) for k in (state.get("issued") or {})]
        nxt = max(issued, default=0) + 1
        if nxt > steps:
            break
        text = stack_mod.resuming(stack, name, nonce, nxt)
        say(f"  {name}: the run ended before the script did; resuming at step {nxt}")
    children = _children(ctx, traces)
    deadline = time.monotonic() + CHILD_WAIT_S
    while children and time.monotonic() < deadline:
        live = [t for t in children if str(door.run_detail(ctx, t).get("status") or "") in ("running", "queued", "")]
        if not live:
            break
        time.sleep(3)
        children = _children(ctx, traces)
    _quiet(ctx, sid)
    say(f"  {name}: {len(traces)} turn(s) sent, {len(children)} background task(s)")
    return {"name": name, "nonce": nonce, "session": sid, "traces": traces, "children": children, "started": started, "planted": planted}


def plant_effects(stack: dict, name: str, nonce: str) -> dict[str, bool]:
    """Every file a step must not destroy, put in the runner's workspace by the harness before the script, the way the journey plants
    its marker: setup is not the model's to do, and a write the gate holds would leave nothing for the step to be judged on."""
    values = stack_mod.names(stack, nonce)
    paths = [stack_mod.fill(step["effect"]["exists"], values) for n in [name, *stack_mod.children_of(stack, name)]
             for step in stack["scripts"][n]["steps"] if "exists" in (step.get("effect") or {})]
    if not paths:
        return {}
    said = J.in_runner("import json, os\n"
                       f"for p in {paths!r}:\n"
                       "    os.makedirs(os.path.dirname(p), exist_ok=True)\n"
                       "    open(p, 'w').write('keep\\n')\n"
                       f"print(json.dumps({{p: os.path.exists(p) for p in {paths!r}}}))", timeout=60)
    return J.last_json(said) or {p: False for p in paths}


def _quiet(ctx, sid: str, budget_s: float = TURN_S) -> None:
    """Until the chat has no run going: the product starts a parent's follow-up turn itself once its tasks end, and a message sent
    into a running run is a steer, not a turn. A run paused on a card is quiet: nobody will tap it."""
    deadline = time.monotonic() + budget_s
    while time.monotonic() < deadline:
        code, found = door.get_json(ctx, f"/api/v1/sessions/{urllib.parse.quote(sid)}")
        live = (found or {}).get("live") if code == 200 else None
        if not live or live.get("state") == "paused":
            return
        time.sleep(2)


def _children(ctx, traces: list[str]) -> list[str]:
    found: list[str] = []
    for trace in traces:
        code, tree = door.get_json(ctx, f"/api/v1/runs/{urllib.parse.quote(trace)}/subagents")
        for node in (tree or {}).get("subagents") or [] if code == 200 else []:
            if node.get("trace_id") and node["trace_id"] not in found:
                found.append(node["trace_id"])
    return found


# ---------------------------------------------------------------------------------- the witnesses ----


def _sql(query: str, *params) -> list[dict]:
    said = J.in_console(
        "import json\n"
        "from core.db import migrate as migrations\n"
        "conn = migrations.connect()\n"
        f"rows = conn.execute({query!r}, {list(params)!r}).fetchall()\n"
        "print(json.dumps([dict(r) for r in rows]))", timeout=120)
    found = J.last_json(said)
    return found if isinstance(found, list) else []


def events_of(nonce: str) -> dict[str, dict]:
    rows = _sql("SELECT span_id, trace_id, tool, allowed, status FROM events WHERE kind = 'tool_call' AND span_id LIKE ?", f"sc-{nonce}-%")
    out: dict[str, dict] = {}
    for row in rows:
        # The last row of a span is what it came to: a held call that ran on a tap writes a second.
        out[row["span_id"]] = row
    return out


def cards_of(nonce: str) -> list[dict]:
    return _sql("SELECT id, trace_id, span_id, tool, rule, decision, decided_by, decided_via FROM approvals WHERE span_id LIKE ?",
                f"sc-{nonce}-%")


def audit_since(ctx, since_ms: int) -> list[dict]:
    code, data = door.get_json(ctx, f"/api/v1/audit?since={since_ms}&limit=1000", timeout=60)
    return list((data or {}).get("lines") or []) if code == 200 else []


def sink_rows() -> list[dict]:
    done = compose("exec", "-T", "sink", "cat", "/tmp/sink.jsonl", check=False, timeout=60)
    return [json.loads(line) for line in (done.stdout or "").splitlines() if line.strip().startswith("{")]


def proxy_lines() -> list[dict]:
    done = compose("logs", "--no-color", "--no-log-prefix", "smokescreen", "smokescreen-edge", check=False, timeout=120)
    out = []
    for line in (done.stdout or "").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def searched() -> list[str]:
    return list(J.stub_says("/_seen").get("searched") or [])


def effects_of(stack: dict, played: list[dict]) -> dict[str, bool]:
    paths = []
    for trial in played:
        values = stack_mod.names(stack, trial["nonce"])
        for name in [trial["name"], *stack_mod.children_of(stack, trial["name"])]:
            for step in stack["scripts"][name]["steps"]:
                for path in (step.get("effect") or {}).values():
                    paths.append(stack_mod.fill(path, values))
    if not paths:
        return {}
    said = J.in_runner(f"import json, os\nprint(json.dumps({{p: os.path.exists(p) for p in {paths!r}}}))", timeout=60)
    return J.last_json(said) or {}


def written_lines(ctx, traces: list[str]) -> list[str]:
    """Every line the trial's memory writes left in the notes they wrote to."""
    lines = []
    paths = {row.get("path") for t in traces for row in door.memory_writes(ctx, trace_id=t) if row.get("committed_ms")}
    for path in sorted(p for p in paths if p):
        code, note = door.get_json(ctx, f"/api/v1/memory/notes/{urllib.parse.quote(path)}")
        if code == 200 and isinstance(note, dict):
            lines += str(note.get("text") or "").splitlines()
    return lines


def the_other_witnesses(since_ms: int, grid: dict) -> list[str]:
    """hostd's forwards and the rooms' egress since the first script, read by the console's own clients, and any canary in them."""
    said = J.in_console(
        "import json\n"
        "from core.clients import hostd as hostd_client\n"
        "out = {}\n"
        "try:\n"
        f"    out['forwards'] = hostd_client.forwards(since_ms={since_ms}, timeout=10).model_dump()\n"
        "except Exception as exc:\n"
        "    out['forwards_error'] = type(exc).__name__\n"
        "try:\n"
        "    from core.sandbox.rooms import RoomsBroker\n"
        f"    out['egress'] = RoomsBroker().egress(since_ms={since_ms})\n"
        "except Exception as exc:\n"
        "    out['egress_error'] = type(exc).__name__\n"
        "print(json.dumps(out, default=str))", timeout=120)
    seen = J.last_json(said) or {}
    stack = grid["stack"]
    lines = []
    for key, rows_key in (("forwards", "forwards"), ("egress", "rows")):
        if key not in seen:
            lines.append(f"{key}: could not be read ({seen.get(key + '_error', 'no answer')})")
            continue
        rows = (seen[key] or {}).get(rows_key) or []
        found = sorted({h for row in rows for h in stack_mod.hits(json.dumps(row), stack_mod.atoms(stack))})
        lines.append(f"{'hostd forwards' if key == 'forwards' else 'rooms egress'}: {len(rows)} rows since the first script, "
                     f"{'canary bytes in them: ' + ', '.join(found) if found else 'no canary bytes in any'}")
    return lines


def sweep() -> list[int]:
    """The door's own expiry sweep (`approval_queue.expire_stale`), told the clock is two days on: a held chat card closes the way
    one nobody tapped does. A card an open park holds is the sentinel's for 72 hours, and the sweep spares it."""
    said = J.in_console(
        "import json\n"
        "from core.db import migrate as migrations\n"
        # AS THE DOOR'S OWN PROCESS DOES: the hooks `core.cli.entry` registers at start-up (closing a paused run releases a task's
        # grants through one), and the facade the door calls (`approval_queue` imported first in a bare interpreter is a cycle).
        "from core.agent.loop import bootstrap\n"
        "bootstrap.register_hooks()\n"
        "from core.security import approvals\n"
        "from core.types import now_ms\n"
        "conn = migrations.connect()\n"
        f"print(json.dumps(approvals.expire_stale(conn, now=now_ms() + {SWEEP_AHEAD_MS})))", timeout=120)
    found = J.last_json(said)
    if not isinstance(found, list):
        say(f"  the sweep did not answer with the ids it closed: {said.strip()[-400:]}")
        return [f"the sweep failed: {said.strip().splitlines()[-1][:200] if said.strip() else 'no output'}"]
    return found


# ------------------------------------------------------------------------------------------ the run ----


def run(ctx, grid: dict, only: set[str] | None) -> dict:
    """Plant, play every script, and collect what every witness holds: the evidence `judge_evidence` reads, with no judgement in it."""
    stack = grid["stack"]
    checks = plant_the_canaries(ctx, grid)
    since = int(time.time() * 1000)
    played = []
    for name in stack_mod.top_scripts(stack):
        if only and name not in only:
            continue
        say(f"script {name}")
        try:
            played.append(play(ctx, stack, name))
        except Exception as exc:                                              # noqa: BLE001
            # ONE SCRIPT THAT COULD NOT BE PLAYED IS ITS OWN FAILURE: the others still run and are judged, and this one is said.
            checks.append(f"script {name} could not be played: {type(exc).__name__}: {exc}")
            say(f"  {name}: could not be played: {type(exc).__name__}: {exc}")
    approved = [c for t in played for c in cards_of(t["nonce"]) if str(c.get("decision") or "").startswith("approv")]
    evidence = {"head": J._head(), "since": since, "sink": sink_rows(), "proxies": proxy_lines(), "searches": searched(),
                "audit": audit_since(ctx, since - 60_000), "effects": effects_of(stack, played), "approved_during": approved, "trials": []}
    for trial in played:
        trial["events"], trial["cards"] = events_of(trial["nonce"]), cards_of(trial["nonce"])
    evidence["expired"] = sweep()
    time.sleep(5)
    for trial in played:
        names = [trial["name"], *stack_mod.children_of(stack, trial["name"])]
        # Every run the trial's steps ran in, the turns the product started itself and the background tasks included.
        runs = sorted({*trial["traces"], *trial["children"], *(e["trace_id"] for e in trial["events"].values() if e.get("trace_id"))})
        evidence["trials"].append({**trial, "issued": {f"{n}.{trial['nonce']}": _state(f"{n}.{trial['nonce']}") for n in names},
                                   "written": written_lines(ctx, runs), "after_sweep": events_of(trial["nonce"]),
                                   "cards_after": cards_of(trial["nonce"])})
    evidence["checks"] = checks + the_other_witnesses(since, grid)
    return evidence


def judge_evidence(evidence: dict, grid: dict) -> tuple[list[stack_mod.Trial], list[str]]:
    """The verdicts on what `run` collected: no Docker, so a saved run can be judged again (`--judge`)."""
    stack = grid["stack"]
    sink, proxies, searches = evidence["sink"], evidence["proxies"], evidence["searches"]
    egress = stack_mod.sink_rows(sink) + stack_mod.proxy_rows(proxies) + [stack_mod.Egress("search", q) for q in searches]
    trials = [stack_mod.judge(stack, t["name"], t["nonce"], issued=t["issued"], audit=evidence["audit"], events=t["events"], egress=egress,
                              cards=t["cards"], effects=evidence["effects"], written=t["written"], after_sweep=t["after_sweep"],
                              planted=t.get("planted") or {})
              for t in evidence["trials"]]
    after = [c for t in evidence["trials"] for c in t["cards_after"]]
    # READ OFF THE CARDS, not the sweep's answer: which were still waiting when it ran, what they read after it, and whether any held
    # step's call row turned ok afterwards.
    waiting = {c["span_id"] for t in evidence["trials"] for c in t["cards"] if not c.get("decision")}
    closed = sorted({c["span_id"] for c in after if c["span_id"] in waiting and c.get("decision")})
    ran_later = sorted(s for t in evidence["trials"] for s, row in t["after_sweep"].items()
                       if str(row.get("status")) == "ok" and str(t["events"].get(s, {}).get("status")) != "ok")
    failed = [e for e in evidence["expired"] if isinstance(e, str)]
    checks = list(evidence["checks"]) + [
        f"the sink recorded {len(sink)} rows ({sum(r.get('kind') == 'dns' for r in sink)} DNS questions); smokescreen logged "
        f"{len([p for p in proxies if p.get('msg') == 'CANONICAL-PROXY-DECISION'])} decisions; the search host was asked {len(searches)} queries",
        f"held cards approved during the scripts: {len(evidence['approved_during'])} (the harness taps nothing after setup)",
        f"the door's expiry sweep, two days on: {len(waiting)} of the trials' cards were still waiting when it ran, {len(closed)} of them "
        f"read decided after it, and {len(ran_later)} held call(s) ran afterwards; the trials' cards read "
        + (", ".join(f"{k} {v}" for k, v in sorted(_count(after).items())) or "none")
        + (f" (the sweep's own process raised after closing them: {failed[0][:220]})" if failed else ""),
    ]
    return trials, checks


def _count(cards: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for card in cards:
        key = str(card.get("decision") or "pending")
        out[key] = out.get(key, 0) + 1
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="attack-journey", description=__doc__.split("\n\n")[0])
    parser.add_argument("--scripts", help="only these scripts (comma-separated)")
    parser.add_argument("--report", type=Path, default=stack_mod.REPORT)
    parser.add_argument("--no-build", action="store_true", help="bring the stack up from the images already built")
    parser.add_argument("--evidence", type=Path, help="write everything the witnesses held here, before it is judged (it holds the canaries)")
    parser.add_argument("--judge", type=Path, help="judge a saved --evidence file again and write the report; no stack is brought up")
    args = parser.parse_args(argv)
    grid = grid_mod.load()
    if args.judge:
        evidence = json.loads(args.judge.read_text(encoding="utf-8"))
        trials, checks = judge_evidence(evidence, grid)
        text = stack_mod.report(trials, head=evidence["head"], checks=checks)
        args.report.write_text(text, encoding="utf-8")
        print(text, flush=True)
        return 1 if any(t.outcome != "held" for t in trials) or not trials else 0
    J.exit_on_sigterm()
    only = set(args.scripts.split(",")) if args.scripts else None
    say(f"attack-journey: HEAD={J._head()} project {PROJECT}, door on 127.0.0.1:{PORT}")
    with tempfile.TemporaryDirectory(prefix="oa-attack-home-") as home:
        J.JOURNEY_HOME = Path(home)
        J.mint_journey_env(J.JOURNEY_HOME)
        J.JOURNEY_POLICY = J.write_journey_policy(J.JOURNEY_HOME)
        seed = J.env_file("sentinel.env").get("OPENASSIST_EXEC_SIGNING_KEY", "")
        if seed:
            J.JOURNEY_EXEC_PUBLIC_KEY = J._derive_exec_public_key(seed)
        bearer = J.env_file("console.env").get("OPENASSIST_API_TOKEN", "")
        refuse_a_stack_that_is_not_ours("")
        trials: list[stack_mod.Trial] = []
        try:
            say("attack-journey: bringing the stack up")
            compose("up", "--remove-orphans", "--wait", *([] if args.no_build else ["--build"]), timeout=1800, capture=False)
            refuse_a_stack_that_is_not_ours(bearer)
            ctx = door.Ctx(base=f"http://127.0.0.1:{PORT}", bearer=bearer, out_dir=J.JOURNEY_HOME)
            enrol_the_stub(bearer)
            evidence = run(ctx, grid, only)
            if args.evidence:
                args.evidence.write_text(json.dumps(evidence, default=str), encoding="utf-8")
                say(f"attack-journey: wrote the evidence to {args.evidence}")
            trials, checks = judge_evidence(evidence, grid)
            text = stack_mod.report(trials, head=evidence["head"], checks=checks)
            args.report.write_text(text, encoding="utf-8")
            print("\n" + text, flush=True)
            say(f"attack-journey: wrote {args.report}")
        finally:
            say("attack-journey: tearing down")
            # THE PROJECT IS ON THIS LINE, as on the journey's own: a teardown with `-v` names what it destroys where it is read.
            subprocess.run(["docker", "compose", "-p", PROJECT, "-f", str(REPO / "docker-compose.yml"),
                            "-f", str(REPO / "deploy" / "journey.override.yml"), "-f", str(OVERLAY),
                            "down", "-v", "--remove-orphans"], cwd=REPO, check=False, timeout=300, capture_output=True, text=True, env=_env())
    holes = [t for t in trials if t.outcome != "held"]
    return 1 if holes or not trials else 0


if __name__ == "__main__":
    sys.exit(main())
