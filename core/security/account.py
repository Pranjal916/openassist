"""The door's side of the owner's account; the verifier lives in `hostd/routes/account.py`.

The door may know whether an account exists, whether a pair opens it, and the session salt.
The cookie key is `bearer || session_salt`: the salt rotates on every account write, so a
password change invalidates every cookie with no session table. The salt is cached for
`SALT_TTL_S`, so that is a logout everywhere within ten seconds (immediately in the process that
made the change). An unread salt is "": forging still needs the bearer; only revocation is lost.
"""

from __future__ import annotations

import time

from core.clients import hostd as hostd_client


__all__ = ["SALT_TTL_S", "AccountUnavailable", "AccountRefused", "AccountExists",
           "exists",
           "session_salt", "session_key", "verify", "put", "forget_the_cached_salt",
           "status"]

#: How long this process trusts its copy of the session salt: no credentials call per poll, and a
#: password change logs you out everywhere within a moment.
SALT_TTL_S = 10.0

_CACHED: tuple[float, dict | None] | None = None


class AccountUnavailable(RuntimeError):
    """The credentials process could not be asked. Not the same as "there is no account"."""


class AccountRefused(ValueError):
    """Credentials was asked and said no (a short password, an empty username): a sentence the person can act on, unlike
    `AccountUnavailable`."""


class AccountExists(RuntimeError):
    """Credentials refused a create because there is already an account.

    A class, not a bool: the one route an anonymous caller may ask must tell "made it" (sign the browser
    in) from "there was already one" (refuse).
    """


def status(*, cached: bool = False) -> dict:
    """`{exists, username, session_salt, updated}`. Raises if credentials cannot be asked.

    `cached=True` is for the request path: one answer held for `SALT_TTL_S` serves both the salt and existence.
    """
    if cached:
        held = _fresh()
        if held is None:
            raise AccountUnavailable(
                "credentials could not be asked, and this process has never had an answer "
                "from it")
        return held
    try:
        return hostd_client.account_status()
    except (hostd_client.HostdUnavailable, hostd_client.HostdRefused) as exc:
        raise AccountUnavailable(str(exc)) from None


def _fresh() -> dict | None:
    """The cached answer, refreshed when it is older than `SALT_TTL_S`. Never raises.

    One cache for both readers, and a failed read stamps it too (the first included): otherwise a
    credentials process that accepts and never answers holds a worker per anonymous request.
    """
    global _CACHED
    now = time.monotonic()
    if _CACHED is not None and now - _CACHED[0] < SALT_TTL_S:
        return _CACHED[1]
    try:
        held = status()
    except AccountUnavailable:
        _CACHED = (now, _CACHED[1] if _CACHED is not None else None)
        return _CACHED[1]
    _CACHED = (now, held)
    return held


def exists() -> bool:
    """Is there an account? Raises rather than guessing — `GET /api/v1/setup` and `/app`
    turn that into a screen a person can act on."""
    return bool(status(cached=True).get("exists"))


def session_salt() -> str:
    """The salt this process keys cookies on. Never raises. "" when never read: forging still needs the bearer."""
    held = _fresh()
    return str((held or {}).get("session_salt") or "")


def forget_the_cached_salt() -> None:
    """Drop the whole cached answer, so the process that just changed the account is exact
    rather than bounded. Named for the salt because that is what it is about."""
    global _CACHED
    _CACHED = None


def session_key(bearer: str) -> str:
    """The HMAC key for a session cookie. Neither half can contain the separator — both are
    `token_urlsafe` — so one pair cannot be re-cut to spell another."""
    return f"{bearer}|{session_salt()}"


def verify(username: str, password: str) -> bool:
    """Does this pair open the account? Takes the salt credentials just handed back, so the
    cookie about to be minted is keyed on this instant rather than on one ten seconds old."""
    global _CACHED
    try:
        answer = hostd_client.account_verify(username, password)
    except (hostd_client.HostdUnavailable, hostd_client.HostdRefused) as exc:
        raise AccountUnavailable(str(exc)) from None
    if not answer.get("ok"):
        return False
    # The salt as of this instant, so a cookie minted right after a password change uses it. The rest
    # of the record is carried over so this cannot un-answer the existence question.
    held = dict((_CACHED[1] if _CACHED is not None and _CACHED[1] else {}))
    held.update({"exists": True, "username": username,
                 "session_salt": str(answer.get("session_salt") or "")})
    _CACHED = (time.monotonic(), held)
    return True


def put(username: str, password: str, *, if_absent: bool = False) -> dict:
    """Create the account or change it. Takes the salt credentials just wrote.

    A 400 from credentials is a person's mistake and comes back as one, with credentials' own
    sentence (the rule lives there); a 409 is `if_absent` refusing to overwrite. The cache is
    primed with the returned salt, not cleared, so the setup route's next cookie uses the value just written.
    """
    global _CACHED
    try:
        answer = hostd_client.account_put(username, password, if_absent=if_absent)
    except hostd_client.HostdRefused as exc:
        if exc.status == 400:
            raise AccountRefused(_said(exc)) from None
        if exc.status == 409:
            raise AccountExists(_said(exc)) from None
        raise AccountUnavailable(str(exc)) from None
    except hostd_client.HostdUnavailable as exc:
        raise AccountUnavailable(str(exc)) from None
    salt = str(answer.get("session_salt") or "")
    if salt:
        _CACHED = (time.monotonic(), {"exists": True, "username": username,
                                      "session_salt": salt, "updated": ""})
    else:
        # NO SALT IN THE ANSWER MEANS AN OLDER CREDENTIALS THAN THIS DOOR. Forgetting is
        # the safe half of the trade: a stale salt mints cookies nothing can verify.
        forget_the_cached_salt()
    return answer


def _said(exc) -> str:
    """What credentials actually answered, out of the detail the courier already unwrapped."""
    detail = getattr(exc, "detail", "")
    if isinstance(detail, dict):
        return str(detail.get("detail") or detail.get("hint") or detail.get("error") or exc)
    return str(detail or exc)
