"""`openassist account`: make the account the door signs you in with, or change it.

`create` and `password` go through the door, where the rules live (refuse a second account, end every
session on change), so no second client can drift from them; they run inside `web` with the bearer
over loopback and need the door up. `status` decides nothing, so it asks credentials directly and
works with the door stopped. The secret arrives on stdin, never argv (`ps`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from core import profile as profile_mod
from core.api import v1 as apiv1
from core.security import account as account_mod


__all__ = ["_cmd_account"]

#: Addresses that mean "every interface": not dialable, and `_TrustedHostGate` refuses them as a Host, so read as loopback.
_WILDCARD = frozenset({"", "0.0.0.0", "::", "[::]", "*"})


def _door() -> str:
    """Where this instance's door answers, from a process beside it: `OPENASSIST_BIND_ADDR`, the source `core/api.resolve_bind`
    reads. A wildcard becomes loopback, the one name the door's Host gate trusts everywhere."""

    bind = os.environ.get("OPENASSIST_BIND_ADDR", "").strip()
    host = "127.0.0.1" if bind in _WILDCARD else bind
    port = os.environ.get("OPENASSIST_PORT", "").strip()
    if not port:
        port = str(profile_mod.active().port or 8000)
    return f"http://{host}:{port}"


def _ask(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """One request to the door with this instance's bearer. Never raises for a refusal."""
    call = urllib.request.Request(
        f"{_door()}{path}", data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"Authorization": f"Bearer {apiv1.api_token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=30) as answer:
            return answer.status, json.loads(answer.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")[:400]
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, {"detail": raw}
    except OSError as exc:  # URLError, timeouts and mid-read drops alike
        return 0, {"detail": f"the door at {_door()} is not answering ({getattr(exc, 'reason', exc)}). "
                             f"It has to be running — this command asks it, so that one "
                             f"set of rules decides who the owner is."}


def _refusal(payload: dict) -> str:
    detail = payload.get("detail") or payload.get("hint") or payload.get("error") or ""
    return str(detail)


def _secret_on_stdin(what: str, example: str) -> str | None:
    """The secret, or None with the sentence already printed."""
    if sys.stdin.isatty():
        print(f"  nothing on stdin. Pipe the {what} in: {example}", file=sys.stderr)
        return None
    value = sys.stdin.read().strip()
    if not value:
        print(f"  nothing on stdin. Pipe the {what} in: {example}", file=sys.stderr)
        return None
    return value


def _cmd_account(args: argparse.Namespace) -> int:
    """`status` (the default) · `create` · `password`."""

    action = getattr(args, "action", "status")

    if action == "status":
        try:
            held = account_mod.status()
        except account_mod.AccountUnavailable as exc:
            print(f"  {exc}", file=sys.stderr)
            return 2
        if not held.get("exists"):
            print("  no account yet. Open this door in a browser and the first screen "
                  "makes it — a username and a password, and it signs you in.")
            print("  or here, with the password on stdin, which is the headless way:")
            print("  printf %s \"$PASSWORD\" | openassist account create --username <name>")
            return 0
        print(f"  username   {held.get('username') or '(unset)'}")
        print(f"  changed    {held.get('updated') or '(unknown)'}")
        print("  a password change signs out every browser, here and everywhere else.")
        return 0

    if action == "create":
        username = (getattr(args, "username", None) or "").strip()
        if not username:
            print("  --username is required.", file=sys.stderr)
            return 2
        password = _secret_on_stdin(
            "password", f'printf %s "$PASSWORD" | openassist account create '
                        f'--username {username}')
        if password is None:
            return 2
        status, payload = _ask("POST", "/api/v1/setup",
                               {"username": username, "password": password})
        if status == 200:
            print(f"  {username}: the account is made. Sign in at {_door()}/app.")
            return 0
        print(f"  {_refusal(payload)}", file=sys.stderr)
        return 2

    password = _secret_on_stdin(
        "new password", 'printf %s "$PASSWORD" | openassist account password')
    if password is None:
        return 2
    # No current password: the door asks for one only when a cookie, not the bearer, proved the request.
    status, payload = _ask("POST", "/api/v1/password", {"new": password})
    if status == 200:
        print("  changed. Every browser signed in with the old one has been signed out.")
        return 0
    print(f"  {_refusal(payload)}", file=sys.stderr)
    return 2
