"""The native API: the substrate both faces sit on, neither a second pipeline (every turn goes
through `core.agent.loop.run.execute_task`: "exactly one pipeline", `docs/decisions.md`). EVERY
view but `public` and `courier` needs the bearer or a signed-in session cookie, reads included; `public` is open and `courier` takes only a
live turn capability. Why a header and not loopback is argued at `require_token`.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import urllib.parse
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request

from core import datadir
from core.runtime import in_container
from core.security.api_token import (
    CORE_MOUNT, TOKEN_ENTRY, token_for, tokens_match, vault_mod, vault_store
)
from core.inference import rows as modelrows_mod
from core.db import migrate as migrations
from core.security import signedout
from core.sessions import automation
from core.agent.loop import frames as frames_mod
from core.util.fingerprint import sha256_hex


__all__ = ["router", "api_token", "token_path", "require_token", "supplied_token",
           "cookie_proves_it", "proved_session", "client_of", "same_origin",
           "MUTATING_METHODS", "NO_ORIGIN",
           "tokens_match", "MODELS", "resolve_model", "CORE_MOUNT", "TOKEN_ENTRY",
           "token_for", "vault_mod", "vault_store",
           "courier", "require_the_cell_bearer"]

# THE ROWS THAT ARE NOT MODELS: Auto (the chat model Settings → Models names) and
# `openassist-raw`, which is off the picker. Everything else a person can pick is a model with
# a name, generated from the enrolled providers below. A row may name a model only if the
# router must then honour it (invariant 6).
MODELS: dict[str, dict] = {
    "openassist-auto":      {"ns": None, "tier": None,
                         "why": "the chat model Settings → Models names"},
    # An address a client may have stored: every model now gets your exact words, so it answers as `openassist-auto` does.
    "openassist-raw":       {"ns": None, "tier": None,
                         "why": "your exact words, as the chat model Settings → Models names"},
}


def model_catalog() -> dict[str, dict]:
    """`MODELS` plus one row per model an enrolled provider can name, resolved at request
    time."""

    out = dict(MODELS)
    # ONE ROW PER MODEL AN ENROLLED PROVIDER CAN NAME (ADR-034 §1). `setdefault` so an
    # `openassist-*` name always wins a collision: they are addresses this project has promised
    # to keep resolving, and a provider slug is a string a person can choose.
    for name, spec in modelrows_mod.provider_rows().items():
        out.setdefault(name, spec)
    return out


def resolve_model(name: str | None) -> dict:
    """Map a picker name onto routing inputs. Unknown names fall back to auto, deliberately: an
    OpenAI-shaped client sends whatever model its config holds, and a 400 is a dead end."""
    # `model_catalog()`, never `MODELS`: the provider rows are generated, and resolving
    # against the static dict would drop every one of them to auto.
    catalog = model_catalog()
    return dict(catalog.get((name or "").strip(), catalog["openassist-auto"]))


#: `CORE_MOUNT`, `TOKEN_ENTRY`, `token_for` and the two vault accessors are defined in
#: `core/security/api_token.py` and re-exported above, so a credential reader need not import the
#: whole HTTP surface to learn two strings.


class TokenUnavailable(RuntimeError):
    """This process cannot resolve its own bearer, and will not invent one that outlives it: in a
    container, "the vault refused" is a misconfigured mount, not a degraded mode. Minting would
    bring the door up healthy holding a bearer no other container has, and every call from them a
    401 that no log explains."""


def token_path() -> Path:
    """The LEGACY file `api_token` migrates FROM, not what it reads."""
    return Path(os.environ.get("OPENASSIST_API_TOKEN_PATH", datadir.data_root() / "api_token"))


def token_hint() -> str:
    """Where to say the bearer lives, for a banner or a 401: a SENTENCE, not a path (it is in the
    vault, there is no file to open), naming `openassist vault`, which answers "what is held and
    since when"."""
    if os.environ.get("OPENASSIST_API_TOKEN"):
        return "OPENASSIST_API_TOKEN in this process's environment"
    return f"the vault, mount {CORE_MOUNT!r}, entry {TOKEN_ENTRY!r} — `openassist vault`"


#: (stamp of the vault entry, token). `api_token()` runs on EVERY authenticated request, and a vault
#: read is a file read plus an AES-GCM decrypt. KEYED ON THE ENTRY'S STAMP, not a TTL, so rotating
#: the credential still takes effect on the next request, with no restart.
_CACHED: tuple[int, str] | None = None


def _entry_mtime() -> int:
    try:
        root = vault_mod().vault_root()
        st = (root / CORE_MOUNT / f"{TOKEN_ENTRY}.json").stat()  # not mtime alone: ties within a tick
        return hash((st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_size)) or 1
    except OSError:
        return 0


def _unavailable_sentence(what_failed: str) -> str:
    """One sentence naming both ways out, for a reader who knows only that nothing works. The vault
    path is resolved, not described: the failure is "that directory is not where you think it
    is"."""
    try:
        where = str(vault_mod().vault_root())
    except Exception:                                                        # noqa: BLE001
        where = "<unresolvable — OPENASSIST_VAULT_DIR>"
    return (f"this instance has no API bearer: the vault at {where} {what_failed}, and "
            f"OPENASSIST_API_TOKEN is not set in this process's environment. Set "
            f"OPENASSIST_API_TOKEN (the deployment mints it into "
            f"~/.openassist/env/console.env), or make the vault directory readable and "
            f"writable by this process.")


def api_token() -> str:
    """The bearer: the environment's, else the vault's, minted on first use (a secret you must set
    up gets set to "dev"). Raises `TokenUnavailable` in three cases: the vault cannot be read, the
    minted token cannot be written, or this is a container and `OPENASSIST_API_TOKEN` is unset
    (refused before the vault is touched). A missing vault entry does not raise; it mints."""
    global _CACHED
    # The deployment injects this: `deploy/mint-secrets.sh` writes it to
    # `~/.openassist/env/console.env`, which nothing tracks. That is the only way four processes
    # agree on one bearer without three of them mounting a vault (invariant 1). It is never written
    # into the repo, a prompt or the brain.
    configured = os.environ.get("OPENASSIST_API_TOKEN")
    if configured:
        return configured

    # IN A CONTAINER, AN UNSET VARIABLE REFUSES BEFORE THE VAULT IS TOUCHED: `console` has no
    # `secrets` mount, and `vault_root()` resolves to a directory on `state`, mounted read-write in
    # `console` too, so the put below would SUCCEED and land a live bearer on the one volume the
    # untrusted room also mounts read-write. Only `deploy/mint-secrets.sh` may mint this value.
    if in_container():
        raise TokenUnavailable(
            "OPENASSIST_API_TOKEN is not set in this container's environment. Only "
            "`deploy/mint-secrets.sh` mints it, into `~/.openassist/env/console.env` — this "
            "process must not invent one."
        )

    stamp = _entry_mtime()
    if _CACHED is not None and _CACHED[0] == stamp and stamp:
        return _CACHED[1]

    try:
        held = vault_store().get(CORE_MOUNT, TOKEN_ENTRY)
        if held and isinstance(held.get("token"), str) and held["token"]:
            _CACHED = (_entry_mtime(), held["token"])
            return _CACHED[1]
    except Exception as exc:                                                 # noqa: BLE001
        raise TokenUnavailable(_unavailable_sentence("could not be read")) from exc

    # THE LEGACY FILE IS MIGRATED, NOT READ: copy, verify, forget, in that order. A delete before a
    # verified read-back puts a live credential in the gap between two calls; the worst case is the
    # token in two places for a moment, never in none. It lives in the vault so that a tarred
    # `./data` does not carry it.
    token = _legacy_token() or secrets.token_urlsafe(32)
    try:
        vault_store().put(CORE_MOUNT, TOKEN_ENTRY, {"token": token})
        if (vault_store().get(CORE_MOUNT, TOKEN_ENTRY) or {}).get("token") == token:
            _forget_legacy()
        _CACHED = (_entry_mtime(), token)
    except Exception as exc:                                                 # noqa: BLE001
        # The vault refused the write. What is lost is durability — and in a deployment
        # where the other three services are handed this value, a bearer only this process
        # knows is not a degraded mode, it is a silent 401 everywhere else.
        raise TokenUnavailable(_unavailable_sentence("could not be written")) from exc
    return token


def _legacy_token() -> str:
    """Whatever the pre-vault 0600 file holds, or "". Never raises."""
    try:
        path = token_path()
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def _forget_legacy() -> None:
    """Remove the pre-vault file, AFTER the vault has been read back and matched: a credential left
    in two places has a custody story that is a guess, and `./data` should tar without it."""
    try:
        path = token_path()
        if path.exists():
            path.unlink()
            vault_mod().audit("migrate", CORE_MOUNT, TOKEN_ENTRY,
                              outcome="from the pre-vault 0600 file")
    except OSError:
        pass


def supplied_token(request: Request) -> str:
    """The bearer this request presents, or "". ONE home, so `require_token` and `_decider` cannot
    disagree. Only `Authorization: Bearer` counts: a second header would also have to stay
    cross-origin-proof."""
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header.lower().startswith("bearer ") else ""


#: The verbs a cookie-proved request has to prove its origin for. GET and HEAD are not
#: here because a cross-site GET is a link, and a product whose reads are dangerous has a
#: different problem than this one.
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def proved_session(request: Request) -> str:
    """The id of the session cookie this instance signed and has not outlived, or "": the cookie
    that VERIFIED, never one merely sent, so a made-up cookie cannot dodge a per-session count."""
    # Deferred imports: neither the served surface nor the credentials client belongs in the import
    # graph of the module every route table here is built from. The two cookie names are
    # `core/views/surfaces/ui.session_cookie_name`'s pair and the reason is written there.
    from core.security import account as account_mod
    from core.views.surfaces import ui as ui_mod

    names = (ui_mod.session_cookie_name(request.url.port), ui_mod.SESSION_COOKIE)
    offered = [request.cookies.get(name) for name in names]
    # BEFORE THE SALT, because resolving it can cost a call to the credentials process and
    # most callers here have no cookie at all — an anonymous prober, or the moment before
    # anyone has signed in. Asking who the account is in order to refuse a request that
    # presented nothing is a network round trip spent on a 401.
    if not any(offered):
        return ""
    key = account_mod.session_key(api_token())
    for value in offered:
        if ui_mod.session_is_valid(value, key):
            sid = value.split(".", 1)[0]
            # A SIGNED-OUT SESSION IS REFUSED though its signature holds (`core/security/signedout.py`): `POST /logout` lists it.
            if not _signed_out(request, sid):
                return sid
    return ""


def _signed_out(request: Request, sid: str) -> bool:
    """Is `sid` a session `POST /logout` ended? Read through the app's own reader, else the default database; fails closed."""
    try:
        opener = getattr(request.app.state, "openassist_conn", None)
        conn = opener() if opener is not None else migrations.open_readonly()
    except (OSError, sqlite3.Error):
        return True
    try:
        return signedout.is_revoked(conn, sid)
    finally:
        conn.close()


def cookie_proves_it(request: Request) -> bool:
    """Has this caller a session cookie this instance signed and has not outlived?"""
    return bool(proved_session(request))


def same_origin(request: Request) -> bool:
    """Does this request say it came from this very page? A cookie, unlike a bearer header, is
    attached by the browser to a request another site caused: `SameSite=Strict` is the first lock,
    this the second."""
    # ABSENT IS REFUSED UNLESS THE BROWSER SAYS SAME-SITE ANOTHER WAY: the bundle's `fetch` attaches
    # `Origin` to every POST, but a FORM NAVIGATION (how the sign-in and first-run pages post)
    # carries none, and refusing it left the first-run wall unable to make an account. So
    # `Sec-Fetch-Site: same-origin` is accepted in its place: like `Origin` it is a forbidden header
    # name, set by the browser and unsettable by page script, and a cross-site form post carries
    # `cross-site` rather than omitting it. Neither present means the caller is not a browser. THE
    # SCHEME IS NOT COMPARED: the netloc already pins host and port, and `request.url.scheme` is
    # `http` behind any TLS terminator (`uvicorn.Config` sets `proxy_headers=False`, so
    # `X-Forwarded-Proto` is ignored): comparing it would refuse every write from a page whose
    # browser sends `Origin: https://host`.
    origin = request.headers.get("origin", "").strip()
    host = request.headers.get("host", "").strip()
    if not origin:
        # THE FALLBACK, and only for an ABSENT `Origin`. A present one that does not match
        # is a cross-origin request whatever else it says, so this is not consulted there.
        return request.headers.get("sec-fetch-site", "").strip().lower() == "same-origin"
    try:
        parsed = urllib.parse.urlsplit(origin)
    except ValueError:
        return False
    return bool(parsed.netloc) and parsed.netloc.lower() == host.lower()


#: The sentence a cookie-proved mutation is refused with. One string, because the refusal has to
#: name the header it looked for rather than say "forbidden": the person reading it is almost always
#: looking at a proxy that rewrote something.
NO_ORIGIN = ("This request proved itself with the session cookie, and a cookie alone is "
             "not proof that you asked for it: a page on another site can make your "
             "browser send one. It needs an `Origin` header naming this very server. Add "
             "the bearer token instead if you are not a browser.")


def require_token(request: Request) -> None:
    """Fail closed, with TWO PROOFS: the bearer, and for a browser (it cannot put a header on a
    navigation) a signed session cookie, so the UI is never handed the token. The cookie is no
    lesser credential."""
    # THIS PORT CAN SPEND, so it is authenticated, and a bearer in a header is real CSRF protection:
    # any website you visit can POST to the loopback port from your browser, but cannot set an
    # `Authorization` header cross-origin without a preflight we refuse. Loopback is not a boundary
    # against a web page; a header is. The page carries no bearer, so nothing that can read the DOM
    # can read it.
    if tokens_match(supplied_token(request), api_token()):
        return
    if cookie_proves_it(request):
        if request.method in MUTATING_METHODS and not same_origin(request):
            raise HTTPException(status_code=403, detail={
                "error": "forbidden", "detail": NO_ORIGIN})
        return
    raise HTTPException(status_code=401, detail={
        "error": "unauthorized",
        # The hint says "answers with your notes ... or acts on them" because reads are behind this
        # check too: a refusal that describes the wrong endpoint sends the reader looking for a
        # write they never made.
        "hint": ("This endpoint answers with your notes, conversations and machine "
                 f"state, or acts on them, so it needs a bearer token, or a session "
                 f"cookie from signing in. The token is in {token_hint()}."),
    })


def require_the_cell_bearer(request: Request) -> None:
    """A live turn capability, never any other bearer: the room's one standing secret is the shared
    cell token, which proves the door's calls to the room and opens nothing here. A capability
    checked fresh by the gateway (`/turns/check`, never cached) proves an admitted turn made the
    call."""
    from core.security import turn as turn_mod

    supplied = supplied_token(request)
    if supplied:
        live, trace = turn_mod.check_turn(supplied)
        if live:
            # The turn this call is made under, as the gateway answered it: a route that needs to know whose turn it is reads it here, never from the body.
            request.state.turn_trace = trace
            return
    raise HTTPException(status_code=401, detail={
        "error": "unauthorized",
        "detail": ("This endpoint is the room's courier door. It takes a live turn "
                   "capability and no other bearer."),
    })


def _decider(request: Request) -> str:
    """WHO is deciding, as far as this system can prove: whoever held this credential, arriving from
    here, not "the owner". The row says which (`token:` or `session:`), fingerprinted, plus the
    address."""
    # A short SHA-256 prefix is not reversible and changes when the token is rotated, so the record
    # tells decisions made under a since-replaced credential apart; loopback and a Tailscale address
    # are different facts about a decision. Deliberately NOT a household subject primitive (that
    # would tell two PEOPLE sharing a machine apart; this tells credentials): the smaller one does
    # not prejudge the larger.
    supplied = supplied_token(request)
    if supplied:
        return (f"token:{sha256_hex(supplied)[:8]}"
                f"@{client_of(request)}")
    # NO BEARER MEANS THE COOKIE: `guarded` refuses a caller that presented nothing, so by now the
    # only other thing it can be is a signed-in browser, and recording `token:none` would say nobody
    # decided. The cookie's own id is fingerprinted the same way: the random half of the signature,
    # new on every sign-in, and not the credential, so the row tells two sessions apart without
    # holding either.
    return f"session:{_session_fingerprint(request)}@{client_of(request)}"


def client_of(request: Request) -> str:
    """The address this request arrives from, or `unknown`."""
    return getattr(getattr(request, "client", None), "host", "") or "unknown"


def _session_fingerprint(request: Request) -> str:
    """Eight characters of the cookie's own id, or `none` if there is somehow no cookie."""
    from core.views.surfaces import ui as ui_mod

    for name in (ui_mod.session_cookie_name(request.url.port), ui_mod.SESSION_COOKIE):
        value = request.cookies.get(name) or ""
        sid = value.split(".", 1)[0]
        if sid:
            return sha256_hex(sid)[:8]
    return "none"


#: EVERY VIEW NEEDS THE BEARER, reads included: they answer with the owner's content (notes by
#: primary key, whole transcripts, runs carrying the literal prompt and answer, approval previews
#: holding the exact object the executor will run, a map of which brains hold credentials). So the
#: split is not read versus write but: does this endpoint answer with the owner's content or the
#: machine's state, or is it the door someone knocks on before they have a credential? The second
#: set is small, named, and lives on `public`.
#: The owner's memory routes a machine-declared request may not write through: the folder, its claims, the persona, reverts and the tidy-up. The persona preview and the import plan write nothing, and only those exact routes are exempt.
_MEMORY_WRITES = ("/api/v1/memory/", "/api/v1/memory-writes/")
_DRY_RUNS = frozenset({("POST", "/api/v1/memory/persona/preview"), ("POST", "/api/v1/memory/import/plan")})


def refuse_automation_writes(request: Request) -> None:
    """A write to the owner's memory from a request that declares automation (`core.sessions.automation.HEADER`) is a 403: a walk or a test keeps nothing there, as its chats do not."""
    path = request.url.path
    if request.method in MUTATING_METHODS and path.startswith(_MEMORY_WRITES) and (request.method, path) not in _DRY_RUNS \
            and automation.declared(request.headers.get(automation.HEADER)):
        raise HTTPException(status_code=403, detail={"error": "forbidden", "detail": automation.NOT_KEPT})


router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token), Depends(refuse_automation_writes)])
guarded = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token), Depends(refuse_automation_writes)])

#: THE DOOR, and everything on it earns its place by argument, not by being a read (`/health`,
#: `/setup`, `/login`). A router of its own rather than an exemption list, because an exemption list
#: is edited by whoever is annoyed by a 401 and a router by whoever is adding a route to the door;
#: the inventory test asserts this set is exactly what is recorded.
public = APIRouter(prefix="/api/v1")

#: THE ROOM'S ONE DOOR, a router of its own because what its routes share is a CALLER. The room's
#: one standing secret is the shared cell token, which proves the door's calls to the room and opens
#: nothing here; this router takes only a live turn capability, never the API bearer, which decides
#: approvals and reads every note. That capability and the bearer are mutually exclusive by
#: construction rather than by review: each router carries exactly one dependency, and a ROUTE-LEVEL
#: `Depends` CANNOT LOOSEN A ROUTER-LEVEL ONE, so a turn capability on `guarded` is a 401 and an API
#: bearer here is a 401. (A route on `guarded` that wanted the bearer and not the cookie cannot:
#: `require_token` has already accepted the cookie, and the CSRF check then refuses with a 403 about
#: a missing header. The answer is a router of its own; `tests/security/test_courier.py` pins the
#: law.)
courier = APIRouter(prefix="/api/v1", dependencies=[Depends(require_the_cell_bearer)])


def _conn(request: Request) -> sqlite3.Connection:
    return request.app.state.openassist_conn()


def _writable(request: Request) -> sqlite3.Connection:
    """A connection that may write. The dashboard opens SQLite read-only so a viewer cannot corrupt
    the ledger by looking; the chat surface has to write, so it opens its own, not the shared
    read-only one."""

    return migrations.connect(request.app.state.openassist_db)


def model_why(spec: dict) -> str:
    """The picker's one-line `why`."""
    return str(spec.get("why") or "")


#: THE ONE SSE ENCODER lives in `core/agent/loop/frames.py` so the room can reach it without importing the
#: door's API package; re-exported here because every caller in this package spells it `_sse`.
_sse = frames_mod.sse


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return value
