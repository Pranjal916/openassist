
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from core.db import migrate as migrations
from core.types import MEMORY_NS, Caps, Event, new_id
from core import datadir
from core.proposals import proposals as proposals_mod
from core.sessions import store as sessions_mod
from core.cli._base import (  # noqa: F401
    await_sync
)
from core.security import cardframe
from core.security import provenance as provenance_mod
from core.inference import router as router_mod
from core import profile as profile_mod
from core import runtime
from core import version as version_mod
from core.cli import childprocs as children_mod
from core.config import routing as dial_mod
from core.tools import overlay as overlay_mod
from core.agent.loop import progress as progress_mod, reap as reap_mod
from core.security import approvals as approvals_mod, audit as audit_mod
from core.security.approvals import UNVERIFIED
import urllib.error
import urllib.request
from core.api.v1 import TokenUnavailable, api_token
from core.security.approvals import CHANGED
from core.agent.loop import relay as relay_mod, replay
from core.agent.loop import resume_retry as resume_retry_mod
from core.jobs import embed as embed_mod
from core.jobs import marks as marks_mod
from core.security import decision_mac
from core.memory.factory import service as memory_service
from core.agent.subagents import tasks as subagents_mod
from core.agent.context.turnintent import TurnIntent


# --------------------------------------------------------------------------- run


async def _run(args: argparse.Namespace) -> int:
    """The terminal's half of a run: explain, print. The pipeline lives in `core.agent.loop.run`, shared
    with the scheduler, so no caller can skip the router, caps, gateway or approval pause."""
    from core.agent.loop.run import RunRequest, execute_task

    conn = migrations.connect()
    migrations.migrate(conn)  # a run must never hit an unmigrated DB

    trace_id = new_id()     # minted here so the plan hook can read the row the run opened

    def on_plan(spec, route, started_ts, memory_used) -> None:
        if args.explain or args.dry_run:
            print(router_mod.explain(route), file=sys.stderr)
        if args.verbose:
            _print_intent(conn, trace_id)

    request = RunRequest(
        trace_id=trace_id,
        text=args.task,
        ns=MEMORY_NS,
        tier=args.tier,
        caps=Caps(
            max_tokens=args.max_tokens,
            max_tool_calls=args.max_tool_calls,
            max_wall_clock_s=args.max_wall_clock,
        ),
        memory=not args.no_memory,
        memory_k=args.memory_k,
        dry_run=args.dry_run,
    )
    outcome = await execute_task(conn, request, on_plan=on_plan,
                                 on_event=_print_event if args.verbose else None)

    if outcome.status == "refused":
        print(f"REFUSED: {outcome.output}", file=sys.stderr)
        if outcome.route is not None:
            print(router_mod.explain(outcome.route), file=sys.stderr)
        return 2
    if outcome.status == "cancelled":
        print("cancelled", file=sys.stderr)
        return outcome.exit_code
    if outcome.status == "dry_run":
        print(f"trace_id={outcome.trace_id}  (dry run — nothing executed)", file=sys.stderr)
        return 0

    print(outcome.output or "(no text output)")
    print(f"\ntrace_id={outcome.trace_id}  events={outcome.events}  "
          f"status={outcome.status}", file=sys.stderr)
    return outcome.exit_code


def _print_intent(conn, trace_id: str) -> None:
    """The turn intent the run was compiled to (`runs.intent`), the line `-v` prints before anything spends."""
    row = conn.execute("SELECT intent FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if row and row["intent"]:
        print(f"  intent: {TurnIntent.from_dict(json.loads(row['intent'])).line()}", file=sys.stderr)


def _print_event(event: Event) -> None:
    print(
        f"  [{event.kind}] {event.model or event.tool} "
        f"in={event.tokens_in} out={event.tokens_out} "
        f"cache_read={event.cache_read} cache_write={event.cache_write} "
        f"cost=${event.cost:.6f} status={event.status}",
        file=sys.stderr,
    )


def _cmd_run(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def _cmd_serve(args: argparse.Namespace) -> int:
    from core.api import serve
    if args.db:
        # A flag outranks the profile; `override`, so the next resolve keeps it.
        profile_mod.override("OPENASSIST_DB", str(args.db))
    active = profile_mod.active()
    port = args.port if args.port is not None else active.port
    print(f"  {active.header()}")

    # A keyless door in a container does not start: it could sign no decision (`decision_mac.startup_refusal`).
    keyless = decision_mac.startup_refusal()
    if keyless:
        print(f"  refused  {keyless}", file=sys.stderr)
        return 2

    # Before the sweep: it tells this role's rows from the cell's only once the role is declared.
    runtime.mark_service()

    # Startup sweep: a killed process leaves a `running` run and an open `operations` row; startup is
    # the one moment the previous process is surely gone (`progress.abandoned`).
    _warn_if_this_is_a_brand_new_database()
    # Exit 2 with a sentence, not a traceback, for a failed migration.
    try:
        _sweep_on_start()
    except Exception as exc:                                                # noqa: BLE001
        print(f"  refused  the schema could not be migrated, so this process will not "
              f"serve against it: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    # Resolved once, before any child spawns or port binds: an unreachable vault exits 2 with a sentence
    # rather than a healthy process that answers 401 to everything.
    try:
        api_token()
    except TokenUnavailable as exc:
        print(f"  refused  {exc}", file=sys.stderr)
        return 2

    _start_children(active)
    # ONE REQUEST AS THE CONSOLE STARTS, so a fresh `policy` volume holds the marks before the first
    # turn ends: until then the sentinel is strict (`core.jobs.marks`).
    marks_mod.request_rebuild()
    # THE CLAIMS' VECTORS: every note written from here on asks for an embedding pass, and one is asked for now to pick up what an earlier process left unembedded (`core.jobs.embed`).
    embed_mod.subscribe()
    embed_mod.request()

    serve(host=args.host, port=port, db=args.db)
    return 0


def _warn_if_this_is_a_brand_new_database() -> None:
    """Say so, loudly, when `serve` is about to create a database instead of opening one.

    `OPENASSIST_DATA_DIR` defaults to `./data`, relative to the current directory, so a server started
    from a subdirectory serves a fresh empty database that looks like data loss. A warning, not a
    refusal: first runs and test fixtures create databases on purpose.
    """

    data_dir = datadir.data_root().resolve()
    repo_data = (version_mod.REPO / "data").resolve()
    if data_dir == repo_data or not (repo_data / "openassist.db").exists():
        return
    if (data_dir / "openassist.db").exists():
        return                      # a deliberate second instance, already populated

    print(f"  WARNING  about to create an EMPTY database at {data_dir}")
    print(f"           the repository's database is at {repo_data} and is not being used.")
    print("           You are almost certainly in the wrong directory: cd to the repo root.")


def _start_children(active) -> None:
    """Run the clock and the gateway as children of the supervised server.

    They restart onto new code with the server. A missing gateway is silent (every tool call is denied),
    so both come from the one registry in `core/cli/childprocs`. Only the instance whose profile sets
    `scheduler_enabled` starts a clock; `openassist schedule daemon` exits 2 anywhere else.
    """

    children_mod.start_all(active)


def _carry_chat_pin_into_chain() -> None:
    """The one-time carry: `models.chat` becomes a one-member `models.chain`, and the old key goes.

    Idempotent; an existing chain wins. Web runs it at boot, as the one service that mounts `policy` read-write.
    """

    path = dial_mod.overlay_path()
    current = overlay_mod.read("routing")
    models = current.get("models")
    if not isinstance(models, dict) or "chat" not in models:
        return
    pinned = str(models.pop("chat") or "").strip()
    if not isinstance(models.get("chain"), list) and "/" in pinned and pinned != "auto":
        models["chain"] = [pinned]
    try:
        overlay_mod.atomic_write(path, current)
        print(f"  carried  models.chat into models.chain in {path}: {models.get('chain')}")
    except OSError as exc:
        print(f"  (chain carry skipped: {type(exc).__name__}: {exc})")


def _sweep_on_start() -> None:
    """Migrate, then close out whatever a previous process left open.

    Migrating here is load-bearing: an interrupted promotion can leave new code on an old schema, and
    the supervisor would keep starting it. Migrations are additive and idempotent.
    """

    try:
        conn = migrations.connect()
    except Exception as exc:                                              # noqa: BLE001
        # A serve that cannot sweep must still serve, but a migration and every reaper skipped is said.
        print(f"  (migration and startup sweep skipped: could not open the database: {type(exc).__name__}: {exc})")
        return
    # No `except`: under compose `web` owns the migration and `cell` waits on web's health, so a
    # swallowed failure would start both against an unmigrated schema. The restart policy needs a failure.
    applied = migrations.migrate(conn)
    if applied:
        print(f"  applied {len(applied)} migration(s) on start: "
              f"{', '.join(str(v) for v in applied)}")
    # THE ROWS THAT PREDATE RECEIPTS: asked at EVERY start, because "once" is the sentinel's (it shuts its own latch with the last batch or the first turn begun) and nothing this database says
    # (`applied`, `schema_version`, a count) may decide it. A row with no receipt after that is outside text.
    vouched = provenance_mod.backfill(conn)
    if vouched:
        print(f"  vouched for {vouched} message(s) of the owner's that predate receipts")
    # A TASK'S REPORT DELIVERED WHILE THE SENTINEL COULD NOT BE ASKED has no receipt and nothing else would ask again: it is stamped here, at every start (it reads as outside text either way).
    stamped = provenance_mod.stamp_reports(conn)
    if stamped:
        print(f"  stamped {stamped} task report(s) the sentinel had not been asked about")
    _carry_chat_pin_into_chain()
    try:
        # The claim index catches up with notes indexed before `claims` existed (`MemoryService.backfill_claims`).

        parsed = memory_service(conn).backfill_claims()
        if parsed:
            print(f"  indexed the claim lines of {parsed} note(s) the claim index had not seen")
    except Exception as exc:
        print(f"  (claim backfill skipped: {type(exc).__name__}: {exc})")
    try:
        # THE LINES WRITTEN BEFORE A LINE NAMED ITS AREA, from a chat in a space, are tagged with it so a sealed area is sealed in them too; best effort, and a pass with nothing left writes nothing.
        tagged = memory_service(conn).tag_areas()
        if tagged:
            print(f"  tagged {tagged} line(s) written from a chat in a space with that space's memory area")
    except Exception as exc:
        print(f"  (area tagging skipped: {type(exc).__name__}: {exc})")
    try:
        stale = progress_mod.sweep_stale(conn)
        # Orphans first (a detached run whose process is gone), then the timeout reaper, so a killed chat
        # does not wait out its cap saying `running`.
        reaped = reap_mod.reap_orphans(conn) + reap_mod.reap_runs(conn)
        if stale or reaped:
            print(f"  swept {stale} abandoned operation(s), {len(reaped)} abandoned run(s) "
                  f"left by a previous process")
        # BACKGROUND TASKS: re-attach a follower to each one the room is still running, and
        # deliver every leg that ended while nobody was here to write it down.

        boot = subagents_mod.on_door_boot(conn)
        if boot["followed"] or boot["reaped"] or boot["owed"] or boot["answered"]:
            print(f"  runs the room had: {len(boot['followed'])} followed, "
                  f"{len(boot['reaped'])} lost, {len(boot['owed'])} report(s) owed, "
                  f"{len(boot['answered'])} answer(s) written")
        # APPROVALS DECIDED AND NEVER CARRIED ON: the restart took the retry's thread, so each card whose run is still paused on its call gets one again.
        retried = resume_retry_mod.on_boot(conn, migrations.db_path())
        if retried:
            print(f"  carrying on {len(retried)} run(s) the owner approved that could not be resumed before")
        # Last: questions whose run was never created, which the reapers above cannot reach.
        explained = memory_service(conn).explain_unanswered()
        if explained:
            print(f"  answered {len(explained)} question(s) that no run was recorded for")
        # Strip markdown from older titles: modelless and bounded to the newest rows.
        # Proposals whose document is gone are closed on that evidence, directly (not via the human-only dismiss verb).
        reaped_proposals = proposals_mod.reap(conn)
        if reaped_proposals:
            print(f"  closed {len(reaped_proposals)} proposal(s) whose document is gone")
        renamed = sessions_mod.resanitise_titles(conn)
        if renamed:
            print(f"  tidied {renamed} conversation title(s) that kept their markdown")
    except Exception as exc:
        print(f"  (startup sweep skipped: {type(exc).__name__}: {exc})")
    finally:
        conn.close()


def _cmd_approve(args: argparse.Namespace) -> int:
    """The irreversible-action pause, made actionable. Listing is the default: no bare command does something irreversible."""

    conn = migrations.connect()
    migrations.migrate(conn)
    audit_mod.ingest(conn)  # pick up anything the gateway recorded since the last look

    if args.id is None:
        if not args.no_critic:
            # Catch-up review for rows the run could not review; rows with a verdict are skipped.
            from core.security.critic import review_quietly

            review_quietly(conn)
        rows = approvals_mod.pending_approvals(conn)
        if not rows:
            print("nothing waiting for approval")
            return 0
        print(f"  {len(rows)} action(s) waiting:\n")
        for row in rows:
            print(f"  [{row['id']:>3}] {row['ns']:<8} {row['tool']:<12} {row['rule']}")
            # The whole command, not the tool name or the audit log's 240-byte `input_digest`: this listing
            # is the terminal's showing (`approve <id> --yes` prints nothing first), so nothing is abbreviated.
            preview = _row_get(row, "preview") or {}
            shown = preview.get("action")
            digest = _row_get(row, "input_digest")
            if shown:
                # The rows the gateway puts above a call's own (it runs past its box, a line was cut) are notes, not the command: they are printed
                # as what they are, and the call's rows follow under the `$`.
                frame, shown = cardframe.split_frame(shown)
                for note in frame:
                    print(f"        {note}")
                head, *rest = shown.splitlines() or [""]
                print(f"        $ {head}")
                for line in rest:
                    print(f"          {line}")
            elif digest:
                print(f"        $ {digest}")
            verdict = _row_get(row, "critic_verdict")
            if verdict:
                mark = {"challenge": "!", "concur": "·"}.get(verdict, "?")
                print(f"      {mark} critic {verdict}: {_row_get(row, 'critic_reason') or '—'}")
            # A "grant" card is headlined from `executor_inputs`, the whole of what its tap binds; `reason`
            # is room-writable and could contradict the verified headline, so it is not printed.
            if preview.get("kind") != "grant":
                print(f"        {row['reason']}")
            print(f"        run {row['trace_id']}  span {row['span_id']}")
            # THE FINGERPRINT OF WHAT WAS JUST PRINTED, which the approve command sends back:
            # the tap binds the action shown here, not whatever the row holds by then.
            if _row_get(row, "preview_verified") is False:
                print(f"        ! {UNVERIFIED}\n")
            else:
                print(f"        approve: openassist approve {row['id']} --yes "
                      f"--shown \"{_row_get(row, 'content_sha256') or ''}\"\n")
        print("  approve with the line under each card      deny with: openassist approve <id> --deny")
        return 0

    decision = "denied" if args.deny else "approved"
    if decision == "approved" and not args.yes:
        print("refusing to approve without --yes: this is the irreversible half", file=sys.stderr)
        return 2
    if decision == "approved" and getattr(args, "shown", None) is None:
        print("refusing to approve without --shown: the tap binds the action you were shown, "
              "so pass the fingerprint `openassist approve` printed under this card",
              file=sys.stderr)
        return 2

    # Deciding goes through the front door (the guarded endpoint): no shell decides without the bearer,
    # and the endpoint already mints the grant, closes a denied run and resumes the paused one.
    return _decide_over_http(args, decision)


def _decide_over_http(args: argparse.Namespace, decision: str) -> int:
    """POST the decision to this instance's own API, with the bearer from disk."""


    # Caught and printed: `api_token()` may refuse (`TokenUnavailable`), and its sentence names the directory to fix.
    try:
        bearer = api_token()
    except TokenUnavailable as exc:
        print(str(exc), file=sys.stderr)
        return 2

    # This instance's own port, so one instance's decision cannot land on another instance's queue.
    port = int(profile_mod.active().port)
    url = f"http://127.0.0.1:{port}/api/v1/approvals/{args.id}/decide"
    sent = {"approve": decision == "approved"}
    if getattr(args, "shown", None) is not None:
        sent["content_sha256"] = args.shown
    body = json.dumps(sent).encode()
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {bearer}"})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            result = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        if exc.code == 409 and '"unverified"' in detail:
            print(f"approval {args.id}: {UNVERIFIED}", file=sys.stderr)
        elif exc.code == 409 and '"changed"' in detail:
            print(f"approval {args.id}: {CHANGED}", file=sys.stderr)
        elif exc.code == 409 and ('"not_paused"' in detail or '"expired"' in detail):
            # `not_paused` and `expired` are real conditions; print the route's `detail`, not "already decided".
            said = None
            try:
                said = json.loads(detail).get("detail")
            except (ValueError, TypeError, AttributeError):
                said = None
            print(f"approval {args.id}: {said or detail}", file=sys.stderr)
        elif exc.code == 409:
            print(f"approval {args.id} is not pending (already decided, or no such id)",
                  file=sys.stderr)
        else:
            print(f"the API refused this decision (HTTP {exc.code}): {detail}", file=sys.stderr)
        return 2
    except OSError as exc:
        # Fail closed and say how to fix it. Writing straight to SQLite as a fallback is
        # precisely the hole this change closes, so there is no fallback.
        print(f"cannot reach this instance's API at {url} ({exc}).\n"
              f"Approvals are decided through it so the decision is authenticated and "
              f"attributable — start the server with `openassist serve` and try again.",
              file=sys.stderr)
        return 2

    status = result.get("status")
    # Withdrawn carries no `decision`, so it is printed before the header, which would say "approved"/"denied".
    if status == "withdrawn":
        print(f"approval {args.id}: withdrawn — "
              f"{result.get('note') or 'a later call in this run replaced it'}")
        return 0
    print(f"approval {args.id}: {result.get('decision', decision)}")
    if status == "granted":
        print(f"  {result.get('output', '')}")
        return 0
    if status == "moot":
        print(f"  {result.get('output', '')}")
        return 0
    if status == "running" and result.get("resumed") is False:
        # `_already_resuming`: the decision is recorded but another tap's resume holds the run, so the
        # "closed" branch below must not run. Only `resumed: false`.
        print(f"  {result.get('note') or 'already resuming — the first tap took it'}")
        return 0
    if result.get("skipped"):
        # A deny on a held call is a skip, not a stop: the model is told "refused by you"
        # and the run carries on, so "closed" would be false (`decide_approval`).
        if result.get("status") == "failed":
            print(f"  the action was not performed, and the run was not continued: {result.get('output') or 'its next step could not be started'}")
            return 0
        print(f"  the action was not performed; run {result.get('trace_id') or ''} "
              f"carries on without it")
        return 0
    if decision == "denied":
        if result.get("trace_id"):
            print(f"  run {result['trace_id']} closed: the action was not performed")
        return 0
    if result.get("resumed"):
        print(f"  run {result.get('trace_id') or ''} resumed")
        output = (result.get("output") or "").strip()
        if output:
            print(f"\n{output}")
        elif result.get("status") == "running":
            # The route answers when the leg is taken up, not when it ends: the answer is
            # written into the conversation (and the run) by the leg itself.
            print("  it is running now; its answer lands in the conversation when it ends")
        return 0
    # Decided, not resumed: the room was unreachable, so the run is still paused. Say so.
    if result.get("status") == "failed":
        print(f"  {result.get('output') or 'the run was not continued'}")
    return 0


def _row_get(row, key: str):
    """`sqlite3.Row` raises IndexError on a missing key rather than returning None, so
    a query written before a migration would crash instead of degrading."""
    try:
        return row[key]
    except (IndexError, KeyError):
        return None


async def _resume(conn, trace_id: str, args: argparse.Namespace) -> int:
    """Continue a run that stopped: paused for approval, killed by a cap, or crashed.

    Through the dispatch, not the loop in this process, so the work runs where the deployment says.
    """

    plan = replay.plan_resume(conn, trace_id)
    if not plan.resumable:
        print(f"cannot resume {trace_id}: {plan.reason}", file=sys.stderr)
        return 2
    outcome = await relay_mod.resume_anywhere(conn, trace_id)
    # The conversation hears about it too, so the chat shows the answer and the next turn is not blind.
    # A no-op for a run that belongs to no conversation.
    sessions_mod.record_outcome(conn, trace_id, outcome, deliver_leg=subagents_mod.deliver_leg)

    if outcome.status == "error" and not outcome.events:
        print(outcome.output, file=sys.stderr)
        return 2

    print(outcome.output or "(no text output)")
    print(f"\ntrace_id={trace_id}  events={outcome.events}  status={outcome.status}  "
          f"(resume #{plan.resumed_count + 1})", file=sys.stderr)
    return outcome.exit_code


def _cmd_resume(args: argparse.Namespace) -> int:
    conn = migrations.connect()
    migrations.migrate(conn)
    return await_sync(_resume(conn, args.trace_id, args))
