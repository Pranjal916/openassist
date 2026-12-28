"""`openassist providers`: the catalog, what is enrolled, and one real call to prove it.

* list (default): every catalog row, its wire, and whether a key is enrolled;
* test `<slug>`: one real, smallest completion, printing its ledger row (tokens, latency, cost);
* enrol `<slug>`: a key into the vault from stdin (never in `ps`); `--base-url` files the endpoint approval;
* models `<slug>`: what the endpoint says it can run;
* forget `<slug>`: drop the key and the endpoint, no approval (withdrawing reach needs no tap);
* chain: the chat chain in order, each member's health, and who would answer now.

`test` is the point: a provider is active when it has answered once at a readable cost, never on
a key's presence alone.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys

from core import datadir as datadir_mod
from core.cost import metering
from core.db import migrate as migrations
from core.clients import hostd as hostd_client
from core.inference import listing, modelcache, probe, refusal
from core.inference.model import ModelUnavailable
from core.security import admission as admission_mod
from core.security import audit as audit_mod
from core.security import hoststore
from datetime import datetime
from core.inference import chain as chain_mod
# No `vault` import: provider keys go through the courier. The endpoint half (`hoststore`) is a
# destination, not a credential, and lives on the policy volume.

__all__ = ["_cmd_providers"]


def _enrolled(slug: str) -> bool:
    """Presence, asked of the process that holds it. Down or unreachable answers False ("needs a key"), never a claim that none is held."""
    try:
        return bool(hostd_client.providers_held().get(slug, {}).get("enrolled"))
    except (hostd_client.HostdRefused, hostd_client.HostdUnavailable):
        return False


def _what_they_said() -> dict:
    """The chain's `model_health` rows: what each provider last said of its key. Empty when the database cannot be read."""
    try:
        conn = migrations.connect()
    except (OSError, sqlite3.Error):
        return {}
    try:
        return chain_mod.health(conn)
    finally:
        conn.close()


def _forget_what_it_said(slug: str) -> None:
    """A new key or a forgotten provider answers nothing yet: lift the refusal the old one drew."""
    conn = migrations.connect()
    try:
        refusal.clear(conn, slug, forget_answers=True)
    finally:
        conn.close()


def _list(args: argparse.Namespace) -> int:
    rows = admission_mod.catalog()
    granted = {r["slug"]: r for r in hoststore.endpoints()}
    said = _what_they_said()
    print("  PROVIDERS")
    print(f"  {'slug':<14} {'group':<8} {'wire':<20} {'key':<12} endpoint")
    for row in rows:
        slug = row.get("slug", "?")
        if not row.get("needs_key"):
            key = "not needed"
        elif refusal.standing(said, slug) == "refused":
            key = "key refused"
        else:
            key = "enrolled" if _enrolled(slug) else "—"
        endpoint = granted.get(slug, {}).get("base_url") or row.get("base_url")
        mark = " (approved)" if slug in granted else ""
        print(f"  {slug:<14} {row.get('group', '?'):<8} {row.get('wire', '?'):<20} "
              f"{key:<12} {(endpoint or '(yours to supply)')}{mark}")
    print("\n  openassist providers enrol <slug>              key on stdin, never in argv")
    print("  openassist providers enrol <slug> --base-url … files the approval that grants a host")
    print("  openassist providers enrol <slug> --base-url … --free  … and that it costs you nothing")
    print("  openassist providers models <slug>             what that endpoint says it can run")
    print("  openassist providers test <slug> --model …     one real call, and what it cost")
    print("  openassist providers forget <slug>             drop the key and the endpoint")
    return 0


def _enrol(args: argparse.Namespace) -> int:
    """The key arrives on stdin, never on the command line: argv is readable through `ps`."""
    slug = args.slug
    if admission_mod.provider(slug) is None:
        print(f"  {slug!r} is not in the catalog. `openassist providers` lists what is.",
              file=sys.stderr)
        return 2
    # The endpoint half goes not in the vault but onto an approval showing the host; nothing reaches it
    # until somebody taps (ADR-034 §3). A CLI that granted it directly would be a second writer.
    if args.base_url:
        try:
            admission_mod.refuse_container_loopback(args.base_url)
            url = hoststore.normalise_base_url(args.base_url)
        except (admission_mod.NotAdmitted, ValueError) as exc:
            print(f"  {exc}", file=sys.stderr)
            return 2
        free = bool(getattr(args, "free", False))
        with migrations.connect(datadir_mod.derived("OPENASSIST_DB", "openassist.db")) as conn:
            filed = audit_mod.file_provider_endpoint(
                conn, slug=slug, base_url=url, host=hoststore.host_of(url), by="cli",
                free=free)
        if filed is None:
            # DEDUPED ON THE SLUG, so a card already pending is not necessarily this card —
            # and a `--free` that went nowhere has to be said out loud rather than swallowed.
            print(f"  {slug}: a decision on this endpoint is already waiting in Approvals."
                  + (" It does not carry your --free declaration; deny it and enrol again."
                     if free else ""))
        else:
            costs = (" It says you declared it free of charge." if free else "")
            print(f"  {slug}: approval #{filed} filed. The card shows {hoststore.host_of(url)};"
                  f" nothing reaches it until you tap.{costs}")

    if sys.stdin.isatty():
        # No key piped, and asking interactively would put it in a terminal's scrollback.
        # Only an error when there was nothing else to do.
        if not args.base_url:
            print("  nothing on stdin. Pipe the key in: "
                  f"`printf %s \"$KEY\" | openassist providers enrol {slug}`", file=sys.stderr)
            return 2
        return 0
    key = sys.stdin.read().strip()
    if not key:
        if args.base_url:
            return 0
        print("  nothing on stdin. Pipe the key in: "
              f"`printf %s \"$KEY\" | openassist providers enrol {slug}`", file=sys.stderr)
        return 2
    try:
        hostd_client.provider_key_put(slug, key)
    except (hostd_client.HostdRefused, hostd_client.HostdUnavailable) as exc:
        print(f"  the key was not stored: {exc}", file=sys.stderr)
        return 1
    _forget_what_it_said(slug)
    print(f"  {slug} enrolled. `openassist vault` shows that it is held, never what it is.")
    print(f"  `openassist providers test {slug} --model <name>` makes one real call.")
    return 0


def _models(args: argparse.Namespace) -> int:
    """What the endpoint says it can run, through hostd where the key is. Cached by `core/inference/modelcache`
    for the model-role pickers: the CLI half of the screen's "Fetch models"."""
    slug = args.slug
    if not slug:
        print("  which provider? `openassist providers` lists them.", file=sys.stderr)
        return 2
    try:
        answer = listing.list_models(slug)
    except (hostd_client.HostdRefused, hostd_client.HostdUnavailable) as exc:
        print(f"  {exc}", file=sys.stderr)
        return 1
    count = modelcache.cache_the_listing(slug, answer)
    names = list(modelcache.models_for(slug))
    print(f"  {slug} at {answer.get('base_url')} serves {count}:")
    for name in names:
        print(f"    {name}")
    print(f"\n  cached, so Settings → Models can offer them as `{slug}/<name>`.")
    return 0


def _forget(args: argparse.Namespace) -> int:
    """Drop the key and the endpoint. No approval — see the route's own docstring."""
    slug = args.slug
    if not slug:
        print("  which provider? `openassist providers` lists them.", file=sys.stderr)
        return 2
    forgot_key = False
    try:
        forgot_key = bool(hostd_client.provider_key_forget(slug).get("forgotten"))
    except (hostd_client.HostdRefused, hostd_client.HostdUnavailable):
        pass
    forgot_endpoint = hoststore.revoke(slug)
    modelcache.forget(slug)
    _forget_what_it_said(slug)
    if not (forgot_key or forgot_endpoint):
        print(f"  nothing was held for {slug}.")
        return 0
    held = " and ".join(x for x in ("the key" if forgot_key else "",
                                    "the endpoint" if forgot_endpoint else "") if x)
    print(f"  {slug}: {held} forgotten. Enrol again to use it.")
    return 0


def _test(args: argparse.Namespace) -> int:
    """One completion through hostd, and what it cost.

    The real call path (`core.inference.probe`: the gate, then the SDK pointed at hostd), so it proves the
    product can use the credential. The endpoint is the enrolled one; no other can be named.
    """
    slug = args.slug
    row = admission_mod.provider(slug)
    if row is None:
        print(f"  {slug!r} is not in the catalog.", file=sys.stderr)
        return 2
    model = args.model or ""
    if not model:
        print("  --model is required: this makes a real call, and which model it bills is "
              "not something to guess at.", file=sys.stderr)
        return 2

    if args.base_url:
        print(f"  --base-url is not taken by `test`: it calls the endpoint enrolled for {slug}. Enrol another with "
              f"`openassist providers enrol {slug} --base-url …` and tap its card.", file=sys.stderr)
        return 2

    try:
        answer = probe.probe(slug, model, contained=bool(args.local_only), budget_remaining_usd=args.budget)
    except (admission_mod.NotAdmitted, ModelUnavailable) as exc:
        # The refusal carries the gate's sentence naming the failed condition: print it.
        print(f"  {exc}", file=sys.stderr)
        return 1

    tokens_in = int(answer.get("tokens_in") or 0)
    tokens_out = int(answer.get("tokens_out") or 0)
    book = metering.estimate_cost(answer.get("model") or model, tokens_in, tokens_out)
    # What the gate said, not a second derivation here that could disagree with it. `book` when absent:
    # never print a zero it cannot stand behind.
    priced = str(answer.get("priced") or "book")
    # Four sentences for four facts: a local model is 0.0000 and says why; a declared-free endpoint is
    # 0.0000 because a card said so; a metered model has a book price; an unpriced metered model cannot
    # get here (the gate refuses it), and says so if it ever does.
    if priced == "on-machine":
        cost = "0.0000 USD   (on this machine — nothing was billed)"
    elif priced == "declared-free":
        cost = ("0.0000 USD   (you declared this endpoint free of charge; nothing was "
                "counted and no budget was consulted)")
    elif book is not None:
        cost = f"{book:.4f} USD"
    else:
        cost = ("UNPRICED — this model is not in the pricebook, and a metered call that "
                "cannot be priced should have been refused before it was made")
    answered = answer.get("model")
    print(f"  {slug} answered on the {answer.get('wire')} wire.")
    print(f"  model      {answered}")
    if answered and answered != model:
        # Say so when the response's model differs from the one asked (the router's `auto` substitutes by design).
        print(f"  asked for {model}; {answered} answered instead")
    print(f"  tokens     {tokens_in} in, {tokens_out} out")
    print(f"  latency    {answer.get('latency_ms')} ms")
    print(f"  cost       {cost}")
    print(f"  said       {json.dumps(answer.get('text', ''))[:120]}")
    return 0


def _chain(args: argparse.Namespace) -> int:
    """The chat chain in order, each member's health, and who would answer now — the same
    body `GET /api/v1/models/chain` serves (`core/inference/chain.describe`)."""


    conn = migrations.connect()
    try:
        seen = chain_mod.describe(conn)
    finally:
        conn.close()
    if not seen["chain"]:
        print(f"  {seen['note']}")
        return 1
    for n, row in enumerate(seen["chain"], 1):
        until = row.get("unavailable_until_ms")
        if row["answers_now"]:
            state = "answers now"
        elif row["available"]:
            state = f"available, but its last try failed ({row['last_failed']})" if row["last_failed"] else "available"
        else:
            # A refused member carries the refusal as its reason and no cooldown;
            # only a cooling member names when it is back.
            state = row.get("reason") or "cooling down"
            if until:
                state += f" until {datetime.fromtimestamp(until / 1000):%H:%M:%S}"
        print(f"  {n}. {row['model']:<40} {state}")
    if seen["note"]:
        print(f"  {seen['note']}")
    return 0


ACTIONS = {"list": _list, "test": _test, "enrol": _enrol, "models": _models,
           "forget": _forget, "chain": _chain}


def _cmd_providers(args: argparse.Namespace) -> int:
    return ACTIONS[getattr(args, "action", None) or "list"](args)
