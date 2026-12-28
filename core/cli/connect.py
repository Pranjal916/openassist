"""`openassist connect`: the consent card, rendered from the manifest and nothing else.

The card is the manifest (ADR-007): a paraphrase is where a scope quietly widens, so every line
comes from `config/connectors/<slug>.json` or labels a field. `tests/cli/test_connect_consent.py`
holds it both ways: a card string not in the manifest fails, and so does a field that never
reaches the card.
"""

from __future__ import annotations

import argparse
import json
import sys

from core.plugins import connectors as connectors_mod
from core.clients import hostd as hostd_client
from core.plugins.connectors import consent

__all__ = ["_cmd_connect"]

# `SETUP`, `_redirect_uri` and `_env_file` live in `core/plugins/connectors/setup.py` (one definition for
# the page and this command) and are re-exported for `tests/cli/test_connect_consent.py`.
from core.plugins.connectors.setup import SETUP, _env_file, _redirect_uri, setup_card  # noqa: E402,F401


def _render_card(manifest) -> str:
    """The consent card. Every value comes from the manifest; every label names its field."""
    raw = manifest.raw
    lines = [
        "",
        f"  CONNECT {raw['name'].upper()}  ({raw['vendor']}, tier {raw['tier']})",
        "",
        "  what it may do",
    ]
    lines += [f"      {scope}" for scope in raw["scopes"]]
    lines += [
        f"      {raw['scope_means']}",
        "",
        "  where it talks to",
    ]
    lines += [f"      {host}" for host in raw["egress_hosts"]]
    lines += ["", "  who holds the credential"]
    custody = raw["custody"]
    lines += [f"      {line}" for line in (custody if isinstance(custody, list) else [custody])]
    lines += ["", "  what would need asking again"]
    lines += [f"      {line}" for line in raw["widening_triggers"]]
    lines += ["", "  disconnecting", f"      {raw['disconnect']}", ""]
    return "\n".join(lines)


def _disconnect(manifest, *, yes: bool) -> int:
    """Withdraw the grant, after saying what else goes with it.

    Google revokes the whole consent of the vendor's one client, so hostd refuses an unacknowledged
    shared disconnect; `--yes` says the sentence was read.
    """
    try:
        result = hostd_client.connector_disconnect(manifest.slug, acknowledge=yes)
    except hostd_client.HostdRefused as exc:
        shared = exc.detail if isinstance(exc.detail, dict) else {}
        # Two refusals: `shared_grant` (siblings go too) is answered by `--yes`; `shared_boundary`
        # (this instance does not own the store) is not, only by an environment variable set on purpose.
        if shared.get("error") == "shared_boundary":
            print(f"  {shared.get('hint')}", file=sys.stderr)
            return 2
        if shared.get("error") != "shared_grant":
            raise
        print(f"  {shared.get('says')}")
        print("  Run it again with --yes if that is what you want.", file=sys.stderr)
        return 2
    print(f"  {manifest.name} disconnected. "
          + ("Revoked with the vendor too."
             if result.get("revoked_upstream")
             else "The local credential is gone; the vendor-side revocation did not "
                  "confirm, so check myaccount.google.com/permissions."))
    return 0



def _agreed(already: bool) -> bool:
    """The tap: not a flag with a default, or the card would be decoration.

    No terminal means nobody agreed: EOF answers no, never a traceback and never yes.
    """
    if already:
        return True
    try:
        return input("  Connect it? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _cmd_connect(args: argparse.Namespace) -> int:
    if getattr(args, "setup", False):
        print(setup_card())
        return 0

    if not args.slug:
        # The listing: what could be connected, and what is.
        try:
            live = hostd_client.connector_status()
        except (hostd_client.HostdUnavailable, hostd_client.HostdRefused) as exc:
            live = {}
            print(f"  (cannot ask hostd whether anything is connected: {exc})",
                  file=sys.stderr)
        for manifest in connectors_mod.load_all():
            state = live.get(manifest.slug, {})
            mark = "connected" if state.get("connected") else "not connected"
            print(f"  {manifest.slug:<10} {mark:<15} {manifest.name}")
        print("\n  openassist connect <name>          read the consent card and connect")
        print("  openassist connect <name> --setup  what Google needs from you first")
        return 0

    try:
        manifest = connectors_mod.load(args.slug)
    except connectors_mod.ManifestError as exc:
        print(f"  {exc}", file=sys.stderr)
        return 2

    if getattr(args, "disconnect", False):
        return _disconnect(manifest, yes=bool(getattr(args, "yes", False)))

    print(_render_card(manifest))
    if getattr(args, "json", False):
        print(json.dumps(manifest.raw, indent=2))
        return 0

    if not _agreed(getattr(args, "yes", False)):
        print("  Nothing was connected.")
        return 1

    try:
        started = consent.begin(manifest.slug)
    except consent.ConsentError as exc:
        print(f"  {exc}", file=sys.stderr)
        return 2
    except hostd_client.HostdRefused as exc:
        print(f"  {exc}", file=sys.stderr)
        print(f"  `openassist connect {manifest.slug} --setup` prints what Google needs first.",
              file=sys.stderr)
        return 2
    except hostd_client.HostdUnavailable as exc:
        print(f"  {exc}", file=sys.stderr)
        return 2

    print("\n  Open this, and sign in as the account you want to read:\n")
    print(f"      {started.url}\n")
    print(f"  The link is good for {int(started.expires_in_s / 60)} minutes and works "
          f"once.")
    return 0
