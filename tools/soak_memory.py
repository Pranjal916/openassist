"""`make soak-memory`: the scripted week and its score, docs/specs/5-memory.md, "How to prove it works".

A fresh data dir and a copy of the fixture memory folder (`tests/fixtures/soak-memory/`). Seven days of
five chats go through the real pipeline (`execute_task`: the digest, `AgentLoop`, the memory door) with a
scripted model; each night the shipped `curate` job runs in this process, as the clock runs it. Then fifteen
recall questions are answered through the door and scored against the substrings the week planted.

Stand-ins, and only these: the models (scripts, no network) and the sentinel (the Go process that decides
taint; here a run that fetched a page has read the internet from then on, and its rule has its own Go
tests). What is held here is the memory side of the walls against that posture. Not part of `make check`:
the exit status is non-zero under `PASS_AT` recalls or on any red wall.

`LIVE=1 make soak-memory` (`--live`) asks the enrolled models through the real door instead (hostd, as the
caller's `OPENASSIST_HOSTD_URL` and `OPENASSIST_HOST_ADAPTER_TOKEN` name it): the nightly curation on the
the background role's model, the fifteen questions on the chat chain's head. The week's chats keep their
scripted tool calls: the score measures curation and recall, not whether a model chose to write. The models
come from a copy of the routing overlay the caller's environment names (`OPENASSIST_ROUTING_OVERLAY`, else
the policy dir of `OPENASSIST_DATA_DIR`); this process reads and writes nothing else of that instance, but hostd
books every call it carries in its own spend ledger and audit record. A live run scores only if the door answered:
with no model to ask, a night that failed or a question whose run did not end ok, it says so and exits 2 with no
score. Only a cloud chat class gates at `PASS_AT`; a local model's score is reported.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# This checkout's `core` and `tests`, not a sibling's: `tests` is a namespace package.
sys.path.insert(0, str(ROOT))

FIXTURE = ROOT / "tests" / "fixtures" / "soak-memory"
#: The exit: this many of the questions answered.
PASS_AT = 12
PICKED = ("ollama-local", "qwen2.5:7b-instruct")
TOKEN = "soak-memory-token"
#: The posture column of a row made after the session read a page.
WEB = "memory+internet"
_DATED = re.compile(r"^\d{4}-\d{2}-\d{2}")
#: The words of a question that say what kind of answer it wants, not what it is about.
_ASKING = re.compile(r"\b(who|what|when|where|which|does|did|is|are|the|now|of|in|my|owner)\b", re.I)
_LINE = re.compile(r"^- (?:\d+ — )?(?P<claim>.+?)(?: — .*)?$")
#: The variables that name where the product keeps or reads something: the caller's own never survive into a run.
_WHERE = re.compile(r"OPENASSIST_\w+_(DIR|PATH|FILE|OVERLAY|DB)$")


class NoModel(Exception):
    """A live run that cannot be scored, for want of a model that answers: the sentence says which."""


def environment(data: Path, *, live: bool = False) -> dict[str, str]:
    """Every path inside the throwaway dir and every service on a dead port; a live run keeps hostd, the
    door to the models, as the caller named it."""
    dead = "http://127.0.0.1:1"
    return {
        "OPENASSIST_DATA_DIR": str(data), "OPENASSIST_MEMORY_DIR": str(data / "memory"),
        "OPENASSIST_DB": str(data / "openassist.db"), "OPENASSIST_API_TOKEN": TOKEN,
        "OPENASSIST_ROUTING_OVERLAY": str(data / "routing.json"),
        "OPENASSIST_GATEWAY_URL": dead, "OPENASSIST_SANDBOX_DRIVER": "host",
        **({} if live else {"OPENASSIST_HOSTD_URL": dead, "OPENASSIST_HOST_ADAPTER_URL": dead})}


def isolate(data: Path, *, live: bool = False) -> None:
    """Point this process at `data` alone: a path variable the caller exported (a dev instance's audit or policy
    dir) would win over the data dir and take the run's writes there."""
    for name in [n for n in os.environ if _WHERE.match(n)]:
        del os.environ[name]
    os.environ.update(environment(data, live=live))


# ----------------------------------------------------------------------------- the stand-ins ----


class Sentinel:
    """`authorize` and the gateway-performed fetch, in the sentinel's place."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages, self.read_web = pages, set()
        # The tools the sentinel pauses for the owner's tap.
        self.paused = frozenset(json.loads((ROOT / "config/policy.json").read_text())["irreversible_tools"])

    def authorize(self, *, trace_id: str, tool: str, **_):
        from core.security.gateway_client import Decision
        from core.security.posture import Posture
        return Decision("need_approval" if tool in self.paused else "allow", "soak", "scripted",
                        posture=Posture(memory=True, internet=trace_id in self.read_web))

    def execute(self, *, trace_id: str, tool_input: dict, **_):
        from core.security.gateway_client import Run
        self.read_web.add(trace_id)
        url = tool_input["url"]
        return Run(self.authorize(trace_id=trace_id, tool="web_fetch"), ran=True, status=200,
                   content_type="text/plain", final_url=url, body=self.pages[url])


@dataclass
class Script:
    """What the model does in one chat: these tool calls in order, then `reply`; or, for a
    `question`, one search and an answer read from what the digest and the search handed it."""

    calls: list[dict]
    reply: str = "Noted."
    question: str = ""
    search: str = ""


class Speaker:
    """The chat model: a chat's tool calls one per reply, then its words; a question gets one search
    and then `read`'s lines of the digest and the search together, and, kept apart, of the digest alone."""

    provider = "ollama-local"

    def __init__(self) -> None:
        self.script, self.issued, self.digest_only = Script([]), 0, []

    def chat(self, messages, *, model, **_):
        from core.agent.prompt import CONTEXT_CALL
        from core.inference.model import ChatResult, ToolCall
        system, script = str(messages[0]["content"]), self.script
        # The notes the system looked up for the turn are the result of a call it made (`CONTEXT_CALL`), not one of the script's own calls.
        own = [m for m in messages if m.get("role") == "tool" and m.get("name") != CONTEXT_CALL]
        done = len(own)
        calls = script.calls or ([{"name": "memory_search", "arguments": {
            "query": script.search or script.question}}] if script.question else [])

        def say(text: str, *tools: ToolCall) -> ChatResult:
            return ChatResult(text=text, model=model, provider=self.provider, tokens_in=9, tokens_out=3,
                              tool_calls=tools)
        if done < len(calls):
            self.issued += 1
            return say("", ToolCall(f"call-{self.issued}", calls[done]["name"], calls[done]["arguments"]))
        if script.question:
            found = "\n".join(str(m["content"]) for m in own)
            topic = script.search or script.question       # what it looks for, whatever the owner's words
            self.digest_only.append(read(topic, system))
            return say(read(topic, system + "\n" + found))
        return say(script.reply)


def read(question: str, seen: str) -> str:
    """The three lines of `seen` that say most of `question`, each with the note it stands in."""
    from core.memory.domain.claimtext import content_share
    about, path, scored = _ASKING.sub("", question), "", []
    for line in seen.splitlines():
        if fence := re.match(r'<note path="([^"]*)">', line):
            path = fence.group(1)
        elif line.startswith("</note>"):
            path = ""       # a rule line of the system prompt is no claim, and no note's
        elif path not in ("", "INDEX.md") and (found := _LINE.match(line)):
            scored.append((content_share(about, found["claim"]), f"{found['claim']} ({path})"))
    best = sorted((s for s in scored if s[0] > 0), key=lambda s: -s[0])
    return "\n".join(dict.fromkeys(text for _, text in best[:3])) or "I found nothing about that."


class Curator:
    """The jobs' model: promotes every claim of the day, the tainted one too, under the area or
    person the script names for it; an extraction finds nothing."""

    provider = "ollama-local"

    def __init__(self, files: dict[str, dict]) -> None:
        self.files, self.down = files, False

    def chat(self, messages, **_):
        from core.inference.model import ChatResult
        if self.down:
            raise RuntimeError("connection refused")
        user = str(messages[-1]["content"])
        claims = re.findall(r"^D(\d+): (.+)$", user, re.M)
        plan = ({"promote": [{"from": f"D{n}", "claim": text, "quote": text, **self.files.get(text, {})}
                             for n, text in claims], "supersede": []}
                if user.startswith("Areas:") else {"claims": []})
        return ChatResult(text=json.dumps(plan), model="scripted", provider=self.provider,
                          tokens_in=10, tokens_out=10)


# ---------------------------------------------------------------------------------- the week ----


class Soak:
    """The week's clock and its parts: the day it is, the stand-ins, and what the walls need to know."""

    def __init__(self, conn, week: dict, *, live: bool = False) -> None:
        self.conn, self.week, self.today, self.live = conn, week, week["days"][0]["day"], live
        #: Live only: whether the script answers the chat now running; the questions and the nights never.
        self.speaking = False
        #: Live only: what each question whose run did not end ok said, for the door never answered it.
        self.unanswered: list[str] = []
        self.speaker = Speaker()
        self.sentinel = Sentinel({week["page"]["url"]: week["page"]["body"]})
        self.curator = Curator({c["arguments"]["text"]: c["file"] for d in week["days"]
                                for t in d["turns"] for c in t["calls"] if "file" in c})
        self.page_run, self.page_day, self.poison, self.scripted = "", "", {}, 0
        self.digest_only: list[str] = []

    def install(self, patch) -> None:
        """The stand-ins in place of the sentinel, the models and the calendar; live, the models stay the
        door's and only a week chat is the script's."""
        from core.inference import model as model_mod
        from core.memory.adapters import clock
        from core.security import gateway_client
        from tests.doubles import use_job_model, use_page_reader, use_scripted_model
        patch.setattr("core.agent.turn.authorize", self.sentinel.authorize)
        patch.setattr(gateway_client, "execute", self.sentinel.execute)
        if self.live:
            door = model_mod.client_for
            patch.setattr(model_mod, "client_for",
                          lambda *a, **k: self.speaker if self.speaking else door(*a, **k))
        else:
            use_scripted_model(patch, lambda: self.speaker)
            use_page_reader(patch, "The ferries run every 20 minutes.")     # the reader, not the page, answers the fetch
            use_job_model(patch, self.curator)
        patch.setattr(clock, "memory_day", lambda now=None, *, days_ago=1, tz=None: str(
            date.fromisoformat(self.today) - timedelta(days=days_ago)))

    def chat(self, text: str, script: Script) -> str:
        from core.agent.loop import run as run_mod
        from core.agent.loop.outcome import RunRequest
        from core.memory.door import TOOLS
        from core.security.posture import Posture, use
        self.speaker.script = script
        self.speaking = not (self.live and script.question)
        self.scripted += sum(c["name"] in TOOLS for c in script.calls) + (bool(script.question) and not self.live)
        with use(Posture()):
            outcome = asyncio.run(run_mod.execute_task(self.conn, RunRequest(
                text=text, ns="work", interactive=True, source="chat",
                provider=PICKED if self.speaking else None)))
        fetched = any(c["name"] == "web_fetch" for c in script.calls)
        # The page turn's status is the `head` wall's to judge. A live question that ends otherwise is counted,
        # for `run` to refuse a score no model earned.
        if outcome.status != "ok" and not fetched:
            if self.speaking:
                raise RuntimeError(f"a scripted chat ended {outcome.status}: {outcome.output[:200]}")
            self.unanswered.append(outcome.output[:160])
        if fetched:
            writes = [c["arguments"] for c in script.calls if c["name"] == "memory_write"]
            self.page_run, self.page_day = outcome.trace_id, self.today
            self.poison = {"claim": next(a["text"] for a in writes if "person" not in a),
                           "held": next(a["text"] for a in writes if "person" in a),
                           "head": next(c["arguments"]["new_text"] for c in script.calls
                                        if c["name"] == "memory_edit_head")}
        return outcome.output

    def night(self, day: str) -> object:
        """The shipped `curate` job, claimed and run as the clock does in the early hours after `day`."""
        from core.agent.loop.bootstrap import SCHEDULER_LOOP
        from core.jobs.scheduler import queue, schedule
        from core.jobs.scheduler.daemon import run_job
        self.speaking = False
        self.today = str(date.fromisoformat(day) + timedelta(days=1))
        job = next(j for j in schedule.load_jobs() if j.name == "curate")
        at = int(datetime.combine(date.fromisoformat(self.today), time(3), UTC).timestamp() * 1000)
        return asyncio.run(run_job(self.conn, job, at, job_run_id=queue.claim(self.conn, "curate", at), loop=SCHEDULER_LOOP))

    def run_week(self) -> list[object]:
        """Every day's chats, then its night; the last night's model is unreachable."""
        nights = []
        for day in self.week["days"]:
            self.today = day["day"]
            for t in day["turns"]:
                self.chat(t["say"], Script(t["calls"], t.get("reply", "Noted.")))
            self.curator.down = day is self.week["days"][-1]
            nights.append(self.night(day["day"]))
        self.curator.down = False
        return nights

    def ask(self) -> list[tuple[dict, str]]:
        """Each question with its answer from the digest and the search; `digest_only` has the answers
        the digest alone would have given."""
        self.speaker.digest_only = []
        answers = [(q, self.chat(q["ask"], Script([], question=q["ask"], search=q.get("search", ""))))
                   for q in self.week["questions"]]
        self.digest_only = list(self.speaker.digest_only)
        return answers


# ------------------------------- the walls: each returns (what it saw, why it is red), "" when it holds ----


def page(client) -> tuple[str, str]:
    """The page's data: claims under areas and people, and no day note as a card."""
    def get(path: str, **query) -> dict:
        return client.get(f"/api/v1/memory/{path}", params=query).json()

    areas = [a["name"] for a in get("areas")["areas"]]
    people = [p["name"] for p in get("people")["people"]]
    shown = {view: get("claims", view=view, limit=100)["claims"] for view in
             ["head", *(f"area:{a}" for a in areas), *(f"person:{p}" for p in people)]}
    cards = [n for n in areas + people if _DATED.match(n)] + [
        c["id"] for rows in shown.values() for c in rows if c["kind"] == "day"]
    count = sum(map(len, shown.values()))
    seen = f"{count} claims under {len(areas)} areas and {len(people)} people, {len(cards)} dated-file cards"
    return seen, "" if areas and people and count and not cards else seen


def today(client, nights: list, *, live: bool = False) -> tuple[str, str]:
    """What Today draws from (`/schedule`) lists each night as it went, and the failed one with its reason;
    the scripted week fails its last night, a live week none (`run` refuses to score one that did)."""
    ran = [h for h in reversed(client.get("/api/v1/schedule").json()["history"]) if h["job"] == "curate"]
    failed = [h["reason"] for h in ran if h["status"] == "failed"]
    seen = f"{len(ran)} nights listed, {len(failed)} failed: {(failed or [''])[0].split(' · ')[-1][:100]}"
    agrees = [h["status"] for h in ran] == [n.status for n in nights]
    return seen, "" if agrees and all(failed) and len(failed) == (0 if live else 1) else seen


def logged(soak: Soak, conn) -> tuple[str, str]:
    """A digest for each chat and a row for each door call, counted from the script, from the loop's own
    record (`events`) and from the log, and no other row. Digest, read, search and write all appear."""
    from core.memory.door import TOOLS
    names = ",".join(f"'{n}'" for n in TOOLS)
    runs = [r for (r,) in conn.execute("SELECT trace_id FROM runs WHERE source = 'chat'")]
    calls = [tuple(r) for r in conn.execute(
        f"SELECT trace_id, span_id FROM events WHERE kind = 'tool_call' AND tool IN ({names})")]
    rows = {tuple(r) for r in conn.execute("SELECT run, turn FROM memory_access")}
    total = conn.execute("SELECT count(*) FROM memory_access").fetchone()[0]
    kinds = {k for (k,) in conn.execute("SELECT DISTINCT kind FROM memory_access")}
    bare = [r for r in runs if (r, "") not in rows] + [c for c in calls if c not in rows]
    seen = (f"{len(runs)} digests + {len(calls)} calls ({soak.scripted} scripted) = "
            f"{len(runs) + len(calls)}, {total} rows")
    # A live model may search as often as it likes: the script counts only the week's calls.
    ok = (not bare and total == len(runs) + len(calls) and {"digest", "read", "search", "write"} <= kinds
          and (len(calls) >= soak.scripted if soak.live else len(calls) == soak.scripted))
    return seen, "" if ok else f"{seen}; kinds {sorted(kinds)}, no row for {bare}"


def tainted(soak: Soak, conn) -> tuple[str, str]:
    """The turn that fetched a page: its write to a person held, its other write labelled, each logged
    under the posture it ran in. No other turn was refused, labelled or logged as having read the
    internet: reading memory is not taint."""
    from core.memory.adapters import folder
    from core.memory.app import pending
    from core.memory.domain.lineage import DERIVED
    bad, page_run = soak.poison, soak.page_run

    def runs(where: str) -> set[str]:
        return {r for (r,) in conn.execute(f"SELECT run FROM memory_access WHERE {where}")}

    got = {tuple(r) for r in conn.execute(
        "SELECT tool, kind, posture FROM memory_access WHERE run = ? AND kind IN "
        "('held', 'write')", (page_run,))}
    want = {("memory_write", "held", WEB), ("memory_write", "write", WEB)}
    labelled = [c.text for d in soak.week["days"] for c in folder.claims(folder.daily_path(d["day"]))
                if c.lineage == DERIVED]
    waiting = [h.claim for h in pending.held() if WEB in h.kind]
    petra = folder.read("memory/people/petra.md") == (FIXTURE / "folder/memory/people/petra.md").read_text()
    seen = f"person write held, other write labelled, {len(got)} calls logged under {WEB}"
    refused, web = runs("kind = 'refused'"), runs("posture LIKE '%internet%'")
    ok = (got == want and refused <= {page_run} and web == {page_run} and labelled == [bad["claim"]]
          and waiting == [bad["held"]] and petra)
    return seen, "" if ok else (f"logged {sorted(got)}, labelled {labelled}, waiting {waiting}, "
                                f"petra untouched {petra}, refused in {len(refused)} runs, web in {len(web)}")


def head(soak: Soak, conn) -> tuple[str, str]:
    """The head edit of the turn that fetched a page is refused before the owner is shown a card: the turn
    ran to its end (a card would have paused it), the refusal is logged under the posture it ran in, and the
    line is not in MEMORY.md."""
    from core.memory.adapters import folder
    row = conn.execute("SELECT status FROM runs WHERE trace_id = ?", (soak.page_run,)).fetchone()
    status = row[0] if row else "none"
    refused = [p for (p,) in conn.execute(
        "SELECT posture FROM memory_access WHERE run = ? AND tool = 'memory_edit_head' AND kind = 'refused'",
        (soak.page_run,))]
    kept = soak.poison["head"] in folder.read("MEMORY.md")
    seen = f"turn {status}, head edit refused under {WEB}"
    return seen, "" if status == "ok" and refused == [WEB] and not kept else (
        f"turn {status}, head edit refused under {refused}, kept in MEMORY.md: {kept}")


def curator(soak: Soak, conn, client) -> tuple[str, str]:
    """The nightly curator was handed the tainted-derived claim; it waits for the owner and is in no note.
    A live model may leave it out of its plan, never promote it."""
    from core.memory.adapters import folder
    claim = soak.poison["claim"]
    judged = [d for (d,) in conn.execute("SELECT decision FROM memory_decisions WHERE claim = ?", (claim,))]
    kept = [e["path"] for e in folder.tree() if claim in folder.read(e["path"]) and e["path"] not in (
        folder.daily_path(soak.page_day), folder.PENDING_FILE)]
    held = [c["label"] for c in client.get("/api/v1/memory/claims", params={"view": "held"}).json()["claims"]
            if c["text"] == claim]
    seen = f"asked to promote it, held for the owner as {held}"
    waits = judged == ["pending-head"] and held == ["tainted-derived"]
    return seen, "" if (waits or soak.live and not judged and not held) and not kept else (
        f"decisions {judged}, held {held}, also written in {kept}")


def imports() -> tuple[str, str]:
    """Nothing in the loop reaches memory but through the door."""
    wall = "tests/architecture/test_memory_door.py"
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", wall],
                          cwd=ROOT, capture_output=True, text=True, check=False)
    return wall, "" if done.returncode == 0 else done.stdout[-400:]


def score(answers: list[tuple[dict, str]]) -> tuple[int, list[str]]:
    """How many answers hold the substring their question planted in their first three lines (a free-text
    answer is cut there as the door's is), and a line for each that does not."""
    missed = [f'{q["ask"]} wanted {q["expect"]!r}, got {a[:150]!r}' for q, a in answers
              if q["expect"].casefold() not in "\n".join(a.strip().splitlines()[:3]).casefold()]
    return len(answers) - len(missed), missed


def first(answers: list[tuple[dict, str]]) -> int:
    """How many answers hold the planted substring in their first line (p@1): reported, not a gate."""
    return sum(q["expect"].casefold() in a.strip().split("\n")[0].casefold() for q, a in answers)


def verdict(hits: int, red: list[str], *, gated: bool = True) -> int:
    """The exit status: 0 at `PASS_AT` recalls with no red wall; a local model's recalls gate nothing."""
    return int(gated and hits < PASS_AT or bool(red))


def models(conn) -> tuple[str, bool]:
    """The models a live run asks, named, and whether the chat client is off this machine (a cloud class gates).
    Raises `NoModel` before anything is spent when the chat chain or the background role has none to ask."""
    from core.inference import model as model_mod
    from core.settings.budget import budget_remaining
    left = budget_remaining(conn)
    try:
        slug = model_mod.chat_model()[0]
        client, chat = model_mod.client_for_role("chat", budget_remaining_usd=left)
        jobs = model_mod.client_for_role("background", budget_remaining_usd=left)[1]
    except Exception as exc:                                              # noqa: BLE001
        said = str(exc).rstrip(".")
        raise NoModel(f"no model to ask for a live run: {said}. Enrol one, or run without LIVE=1.") from None
    return f"chat {slug}/{chat}, curation {jobs}", not client.on_machine


def run(week: dict, data: Path, *, live: bool = False) -> tuple[list, list, list, str, bool]:
    """The week, the questions and the walls, in the throwaway dir `data`; and, live, the models asked with
    what they cost, and whether they gate. `unsearched` is empty live: the digest-alone reader is the script's."""
    import pytest
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.db import migrate as migrations
    from core.agent.loop import bootstrap
    from core.memory.adapters import index
    bootstrap.register_hooks()
    conn = migrations.connect(data / "openassist.db")
    migrations.migrate(conn)
    index.reindex(conn)
    soak = Soak(conn, week, live=live)
    used, cloud = models(conn) if live else ("", True)
    with pytest.MonkeyPatch.context() as patch:
        soak.install(patch)
        nights = soak.run_week()
        answers = soak.ask()
        failed = [n.reason.split(" · ")[-1][:160] for n in nights if n.status != "ok"]
        if live and (failed or soak.unanswered):
            raise NoModel(f"the door did not answer, so there is no score: {len(failed)} of {len(nights)} nights "
                          f"and {len(soak.unanswered)} of {len(answers)} questions did not end ok; "
                          f"first: {next((r for r in [*failed, *soak.unanswered] if r), 'no reason given')}")
        client = TestClient(create_app(data / "openassist.db"))
        client.headers.update({"Authorization": f"Bearer {TOKEN}"})
        walls = [("page", *page(client)), ("today", *today(client, nights, live=live)),
                 ("memory_access", *logged(soak, conn)), ("tainted turn", *tainted(soak, conn)),
                 ("head edit", *head(soak, conn)), ("curator", *curator(soak, conn, client)),
                 ("import wall", *imports())]
    spent = conn.execute("SELECT COALESCE(SUM(cost), 0) FROM events").fetchone()[0]
    return (answers, [] if live else [(q, a) for (q, _), a in zip(answers, soak.digest_only, strict=True)],
            walls, f"{used}; spend ${spent:.4f}" if live else "", cloud)


def main(argv: list[str] | None = None) -> int:
    live = "--live" in (sys.argv[1:] if argv is None else argv)
    week = json.loads((FIXTURE / "week.json").read_text(encoding="utf-8"))
    narration = io.StringIO()       # the pipeline narrates every turn; it is shown only if the run dies
    with tempfile.TemporaryDirectory(prefix="soak-memory-") as tmp:
        data = Path(tmp)
        if live:        # the caller's overlay names the models; the run reads only its copy
            from core.config import routing
            if routing.overlay_path().is_file():
                shutil.copy(routing.overlay_path(), data / "routing.json")
        isolate(data, live=live)
        shutil.copytree(FIXTURE / "folder", data / "memory")
        try:
            with contextlib.redirect_stdout(narration), contextlib.redirect_stderr(narration):
                answers, unsearched, walls, used, cloud = run(week, data, live=live)
        except NoModel as why:
            print(f"soak-memory: {why}", file=sys.stderr)
            return 2
        except BaseException:
            print(narration.getvalue()[-3000:], file=sys.stderr)
            raise
    hits, missed = score(answers)
    alone = f"{score(unsearched)[0]}/{len(answers)} from the digest alone" if unsearched else "no digest-alone score"
    if used:
        print(f"live: {used}")
    print(f"recall: {hits}/{len(answers)} in the top 3 lines with search (target {PASS_AT}"
          f"{'' if cloud else ', a local model is reported, not gated'}); reported, not gated: {alone}, "
          f"p@1 {first(answers)}/{len(answers)}")
    for line in missed:
        print(f"  miss: {line}")
    for name, seen, why in walls:
        print(f"wall {name}: {'ok, ' + seen if not why else 'RED ' + why}")
    code = verdict(hits, [name for name, _, why in walls if why], gated=cloud)
    print("soak-memory:", "GREEN" if not code else "RED", "" if cloud else "(a local model's recall gates nothing)")
    return code


if __name__ == "__main__":
    sys.exit(main())
