"""The small, non-streaming half of talking to hostd: short question-and-answer calls.

The streaming run path is the adapter's (`claude_code.py`); the two fail differently and want different
timeouts. Nothing here returns a credential, and no parameter could ask for one: core asks hostd for DATA
and hostd attaches the token. A test requires the Keychain service name to be absent from this file.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from typing import TypeVar
from urllib.parse import quote, urlencode, urlsplit

from core import runtime
from core.clients import hostd_api as api

__all__ = ["HostdUnavailable", "HostdRefused", "SHARED_BOUNDARY_ENV", "base_url",
           "account_status", "account_put", "account_verify", "egress_hosts", "egress_put", "egress_forget",
           "default_base_url", "is_loopback", "is_shared", "shared_boundary_refusal",
           "connector_status", "connector_disconnect", "connector_withdrawal", "connector_start", "connector_callback", "HostdUnanswered",
           "fetch_json", "vault_trail", "vault_audit", "forwards", "models_chosen", "models_chosen_add", "models_chosen_remove", "models_enforce", "vault_replace", "vault_forget",
           "PROBE_MESSAGES", "PROBE_MAX_TOKENS", "use_bearer_override", "bearer"]

DEFAULT_BASE_URL = "http://127.0.0.1:8787"

#: What an operator sets to say the shared boundary is what they meant.
SHARED_BOUNDARY_ENV = "OPENASSIST_ALLOW_SHARED_BOUNDARY"

#: The smallest question that yields a real answer and bill; not empty, since several providers reject that.
#: The one definition, shared by the CLI's `providers test` and the API's `providers_test`.
PROBE_MESSAGES = [{"role": "user", "content": "Reply with the single word: ok"}]

#: Room for a reasoning model to think before "ok"; too small, the completion is empty and the key cools down.
PROBE_MAX_TOKENS = 256


class HostdUnavailable(RuntimeError):
    """hostd is not answering (restart the vault service). Distinct from a refusal (a token or a scope)."""


class HostdUnanswered(HostdUnavailable):
    """hostd took the request and did not answer in time, or the connection broke after. Says nothing about
    whether the work was done: a consent callback may still have stored the credential."""


class HostdRefused(RuntimeError):
    """hostd answered and said no.

    Carries the status code: a 503 from the connector routes means "no Google project yet" (a setup card),
    not a broken feature. `status` is 0 when the refusal did not come from an HTTP answer.
    """

    def __init__(self, message: str, *, status: int = 0, detail=None) -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


def base_url() -> str:
    """Where hostd answers: the one address, under either of its two names (the adapter name wins).

    Resolved here and nowhere else; `capability._environment_fingerprint` names them only to invalidate its
    snapshot when the address moves.
    """
    return (os.environ.get("OPENASSIST_HOST_ADAPTER_URL")
            or os.environ.get("OPENASSIST_HOSTD_URL")
            or DEFAULT_BASE_URL).rstrip("/")


#: `base_url` under the name the adapter's `claude_code.py` re-exports: the adapter imports hostd's address
#: from core.
default_base_url = base_url


def is_loopback(url: str) -> bool:
    """Whether a base URL points at this machine (`[::1]` included); the zero-egress test uses it to tell
    the host adapter from the internet. It is the one loopback set."""
    host = (urlsplit(url).hostname or "").lower()
    return host in runtime.on_machine_hosts()


#: Set by `core.security.capability` at import: `core.clients` sits below `core.security`, so that module
#: reaches down here.
_bearer_override = None


def use_bearer_override(fn) -> None:
    """Let a higher layer say which bearer `_token()` prefers, ahead of either env token."""
    global _bearer_override
    _bearer_override = fn


def _token() -> str:
    """The current turn's capability if one is in flight, else the console's standing bearer
    (`console.env`/`vault.env`'s `OPENASSIST_HOST_ADAPTER_TOKEN`) if this process has one. The agent holds
    no standing bearer (doctrine rule 3).
    """
    if _bearer_override is not None:
        current = _bearer_override()
        if current:
            return current
    return os.environ.get("OPENASSIST_HOST_ADAPTER_TOKEN", "")


def _require_bearer() -> str:
    """`_token()`, or a refusal (`status=0`) BEFORE the request leaves, never an empty `Bearer ` that hostd
    would answer with a misleading 401."""
    token = _token()
    if not token:
        raise HostdRefused(
            "no turn capability is in flight in this process, and the agent holds no "
            "standing bearer", status=0)
    return token


#: The turn's capability, or the refusal made before anything is sent: what the provider SDKs present to hostd.
bearer = _require_bearer


#: How much of a refusal's message is kept: the SDK lane's cap (`sdk._described`), so the provider's body
#: survives.
MESSAGE_CAP = 1000


def _refusal(exc: urllib.error.HTTPError, path: str, name: str = "hostd") -> HostdRefused:
    """An HTTP refusal from hostd, parsed BEFORE anything is capped.

    The `{"detail": {...}}` object names the error; capping raw text first would cut the JSON. Only the
    message is capped.
    """
    raw = exc.read().decode(errors="replace")
    detail = raw[:400]
    said = raw[:400]
    try:
        parsed = json.loads(raw)
        detail = parsed.get("detail", parsed) if isinstance(parsed, dict) else parsed
    except (ValueError, TypeError):
        pass
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        detail = {**detail, "message": detail["message"][:MESSAGE_CAP]}
        said = detail["message"]
    return HostdRefused(f"{name} answered {exc.code} for {path}: {said}",
                        status=exc.code, detail=detail)


def fetch_json(path: str, *, method: str = "GET", body: dict | None = None,
               timeout: float = 30.0, opener=None, base: str | None = None) -> dict:
    """One request to hostd, with the bearer attached and the error taxonomy applied. The body is sent as
    given. A `base` is another service (the channels service), which gets no bearer: hostd's is hostd's alone."""
    data = json.dumps(body).encode() if body is not None else None
    bearer = {} if base else {"Authorization": f"Bearer {_require_bearer()}"}
    request = urllib.request.Request(
        f"{base or base_url()}{path}", data=data, method=method,
        headers={**bearer, "Content-Type": "application/json"})
    send = opener or urllib.request.urlopen
    try:
        with send(request, timeout=timeout) as response:
            return json.loads(response.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raise _refusal(exc, path, "The channels service" if base else "hostd") from None
    except urllib.error.URLError as exc:
        name, who = ("The channels service", "It") if base else ("hostd", "The vault service (hostd)")
        raise HostdUnavailable(
            f"{name} is not reachable at {base or base_url()} ({exc.reason}). {who} is not running — restart it.") from None
    except OSError as exc:
        # A hung process is not a reachable one: a timeout waiting for the answer is a bare `TimeoutError`
        # from `getresponse()`, not a `URLError`, and must not reach the sign-in page as an internal error.
        name, who = ("The channels service", "It") if base else ("hostd", "The vault service (hostd)")
        raise HostdUnavailable(
            f"{name} accepted at {base or base_url()} and did not answer ({exc!r}). {who} is not answering — restart it.") from None


_A = TypeVar("_A", bound=api.Answer)


def _answer(model: type[_A], path: str, *, method: str = "GET", body: api.Ask | None = None,
            timeout: float = 30.0) -> _A:
    """`fetch_json`, its body built from and its answer read into `hostd_api`'s models: the one shape this and hostd's routes import.
    An answer that is not the model is a `ValueError` (pydantic's, which never shows the value), as an answer that is not JSON is."""
    sent = None if body is None else body.model_dump()
    return model.model_validate(fetch_json(path, method=method, body=sent, timeout=timeout))


def connector_status() -> dict[str, api.ConnectorState]:
    """`{slug: ConnectorState}` for every connector with a manifest."""
    return _answer(api.ConnectStatus, "/v1/connect/status").connectors


def connector_start(slug: str, *, redirect_uri: str = "", scopes: Sequence[str] | None = None) -> api.ConnectStarted:
    """Mint a consent flow. Returns the URL a browser has to visit and nothing else.

    `redirect_uri` is the caller's own callback (the browser reaches the caller, never hostd); hostd refuses
    one that is not a loopback origin on a callback path. Empty means hostd's own (a terminal flow). `scopes`
    is part of the consent's card (hostd refuses more, or less than its floor); none is the whole card.
    """
    body = api.ConnectStart(**({"redirect_uri": redirect_uri} if redirect_uri else {}),
                            **({} if scopes is None else {"scopes": list(scopes)}))
    return _answer(api.ConnectStarted, f"/v1/connect/{slug}/start", method="POST", body=body)


#: Longer than hostd's worst callback: code exchange (30 s per socket op), account probe (60 s), then the
#: store.
CALLBACK_TIMEOUT_S = 120.0


def connector_callback(*, code: str | None, state: str | None, error: str | None,
                       redirect_uri: str) -> tuple[int, str | None]:
    """Hand the browser's return from Google to hostd, which spends the ticket: hostd's status and its page
    (None when it answered something else).

    Not `fetch_json`, which names its path in every refusal: the code is in the query, and nothing raised here
    carries the URL. No bearer: the ticket is the guard. A refused connection is `HostdUnavailable`; a timeout
    or broken connection is `HostdUnanswered` (hostd may have finished).
    """
    wanted = {"code": code, "state": state, "error": error, "redirect_uri": redirect_uri}
    request = urllib.request.Request(
        f"{base_url()}/v1/connect/callback?{urlencode({k: v for k, v in wanted.items() if v})}")
    try:
        with urllib.request.urlopen(request, timeout=CALLBACK_TIMEOUT_S) as response:
            return response.status, _page(response)
    except urllib.error.HTTPError as exc:
        return exc.code, _page(exc)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise HostdUnanswered("hostd did not answer the consent callback in time.") from None
        raise HostdUnavailable(
            f"hostd is not reachable at {base_url()}. "
            "The vault service (hostd) is not running — restart it.") from None
    except OSError:
        raise HostdUnanswered("hostd did not answer the consent callback in time.") from None


def _page(answer) -> str | None:
    """The body of an answer that is a page, else None: a JSON refusal is not for a browser."""
    body = answer.read().decode(errors="replace")
    return body if answer.headers.get_content_type() == "text/html" else None


def connector_client_setup(vendor: str, fields: dict) -> api.ClientHeld:
    """Forward one vendor's OAuth client setup to the process allowed to hold it.

    `fields` is opaque on purpose: `tests/repo/test_connector_custody.py` refuses to let this module NAME a
    credential field, since a named parameter is one a future caller can fill from a store rather than a
    person. The field names live only in the browser and in hostd.

    Given up: the value transits core's memory (the browser can only reach core). It is written and returned
    nowhere, and it is an OAuth client secret, not the refresh token, which hostd alone mints and holds.
    """
    return _answer(api.ClientHeld, "/v1/connect/client", method="POST",
                   body=api.ClientSetup.model_validate({"vendor": vendor, **fields}))


def provider_key_put(slug: str, key: str) -> api.ProviderKeyStored:
    """Hand a provider key to the process allowed to hold one. Answers that it is held.

    The secrets volume is mounted in `credentials` alone, so core must not seal it itself. The value transits
    this process's memory (the browser reaches only web), written nowhere and read back by nothing. Described,
    not shown: `tests/repo/test_connector_custody.py` greps this package's source, docstrings included.
    """
    return _answer(api.ProviderKeyStored, f"/v1/providers/{slug}/key", method="PUT", body=api.ProviderKeyPut(key=key))


def provider_key_forget(slug: str) -> api.ProviderKeyForgotten:
    """Drop it. `forgotten` — never an error when there was nothing to drop."""
    return _answer(api.ProviderKeyForgotten, f"/v1/providers/{slug}/key", method="DELETE")


def models_chosen_add(pairs: Sequence[tuple[str, str]], *, source: str, replace: bool = False, seq: int | None = None) -> api.ModelsChosen:
    """Tell the vault the owner chose these `(slug, model)` pairs by `source` (`core.inference.chosen.owner_chose` is the one caller)."""
    return _answer(api.ModelsChosen, "/v1/models/chosen", method="PUT", timeout=10.0,
                   body=api.ModelsChosenPut(add=[[slug, model] for slug, model in pairs], source=source, replace=replace, seq=seq))


def models_chosen(*, timeout: float = 10.0) -> api.ModelsChosen:
    """The pairs the vault holds as chosen and its observe counters: metadata, for the Models page and the doctor."""
    return _answer(api.ModelsChosen, "/v1/models/chosen", timeout=timeout)


def models_chosen_remove(pairs: Sequence[tuple[str, str]] = (), *, slug: str | None = None) -> api.ModelsChosen:
    """The owner let these pairs go, whatever acts added them; or, with `slug`, every pair of that provider."""
    body = api.ModelsChosenRemove(slug=slug) if slug is not None else api.ModelsChosenRemove(pairs=[[s, m] for s, m in pairs])
    return _answer(api.ModelsChosen, "/v1/models/chosen/remove", method="POST", body=body, timeout=10.0)


def models_enforce(on: bool, roles: Mapping[str, Sequence[tuple[str, str]]] | None = None) -> api.ModelsChosen:
    """Turn refusing models the owner did not choose on or off. On sends each role's pairs (`hostd/chosen.ROLES`); a role on a pair not
    chosen is a `HostdRefused` 409 whose `detail["roles"]` names it."""
    body = (api.ModelsEnforce(on=True, roles={role: [[s, m] for s, m in found] for role, found in (roles or {}).items()}) if on
            else api.ModelsEnforce(on=False))
    return _answer(api.ModelsChosen, "/v1/models/enforce", method="PUT", body=body, timeout=10.0)


def providers_held(*, timeout: float = 30.0) -> dict[str, api.ProviderHeld]:
    """`{slug: ProviderHeld}` (enrolled, version, created, updated, custodian): presence, never a value."""
    return _answer(api.ProvidersHeld, "/v1/providers", timeout=timeout).providers


def vault_entries(*, timeout: float = 30.0) -> list[api.VaultEntry]:
    """What the vault holds: one `VaultEntry` (id, service, kind, scoped_to, state, version, ...) per name,
    never a value.

    The read is a custody access hostd logs by actor and grant; a log that will not write answers
    `HostdRefused` (503).
    """
    return _answer(api.VaultEntries, "/v1/vault", timeout=timeout).entries


def vault_put(fields: dict) -> api.VaultStored:
    """Forward one typed entry (`kind`, `name`, secret) to the process that holds the store.

    `fields` is opaque for `connector_client_setup`'s reason. Answers the list's row for it, never the value.
    """
    return _answer(api.VaultStored, "/v1/vault", method="POST", body=api.VaultPut.model_validate(dict(fields)))


def vault_replace(kind: str, name: str, value: str, plugin: str | None = None, origin: str | None = None) -> api.VaultHeld:
    """Hand one typed value to hostd, held under `name` in place of any before. Answers `held` and its
    version, never the value. `plugin` and `origin` name the plugin it was typed for: hostd lends it to that
    plugin's room alone.

    The value is a parameter here and nowhere else under `core/` (`vault_put`'s reason): the owner's
    keystrokes in transit. Written nowhere, returned by nothing; `kind` and `name` are quoted into the path.
    """
    body = api.VaultReplace(value=value, **({"plugin": plugin, "origin": origin or ""} if plugin else {}))
    return _answer(api.VaultHeld, f"/v1/vault/{quote(kind, safe='')}/{quote(name, safe='')}", method="PUT", body=body)


def vault_forget(kind: str, name: str, *, plugin: str | None = None, origin: str | None = None) -> api.VaultForgotten:
    """Have the holder forget what it holds under `name`. Answers `forgotten`, false for a name nothing held: never an error for that. With `plugin`
    (and its `origin`) only an entry kept for exactly that plugin is forgotten, so a removal never takes what another plugin's page typed."""
    query = f"?plugin={quote(plugin, safe='')}&origin={quote(origin or '', safe='')}" if plugin is not None else ""
    return _answer(api.VaultForgotten, f"/v1/vault/{quote(kind, safe='')}/{quote(name, safe='')}{query}", method="DELETE")


def vault_trail(at: int = 0, *, timeout: float = 5.0) -> api.TrailHead | None:
    """The custody trail's `{lines, head, at_hash}` as hostd's `/v1/vault/trail` reports it to the full bearer (line
    `at`'s hash in `at_hash`), or None from a hostd that predates the field. Metadata, never a value."""
    return _answer(api.VaultTrail, f"/v1/vault/trail?at={int(at)}", timeout=timeout).vault_trail


def vault_audit(limit: int, name: str | None = None, kind: str | None = None, *, timeout: float = 30.0) -> api.VaultAudit:
    """The vault's access log: `{rows, lines, break_at}`, newest first, narrowed to one held name when given.

    Rows carry actor, action, path, why and whether the chain still vouches for them, never a value. Reading
    it leaves no custody row.
    """
    query = urlencode({k: v for k, v in (("limit", int(limit)), ("name", name), ("kind", kind)) if v is not None})
    return _answer(api.VaultAudit, f"/v1/vault/audit?{query}", timeout=timeout)


def forwards(trace: str | None = None, *, since_ms: int | None = None, span: str | None = None, limit: int = 500, timeout: float = 10.0) -> api.Forwards:
    """hostd's record of each forward, oldest first, at most `limit` (ceiling 500): of one `trace` (one `span`
    when given) or, exactly one of the two, of every trace since `since_ms` (newest kept when cut).
    `{"forwards": [{fwd, ts_ms, trace, span, slug, path, reservation, gate, status, head_ms, end_ms}],
    "truncated": bool}`; `gate` is smokescreen's answer to the CONNECT, `status` the provider's, `pending` or
    `unreachable`. Never a value, not a custody access. Hand it whole to `core.security.keyproof.proof`."""
    query = urlencode({k: v for k, v in (("trace", trace), ("since_ms", since_ms), ("span", span), ("limit", int(limit))) if v is not None})
    return _answer(api.Forwards, f"/v1/forwards?{query}", timeout=timeout)


def account_status(*, timeout: float = 10.0) -> api.AccountStatus:
    """`{exists, username, session_salt, updated}`: presence and a rotation counter, never the verifier.

    The session salt is not a credential (see `hostd/server`): a cookie is keyed on the bearer AND the salt.
    """
    return _answer(api.AccountStatus, "/v1/account", timeout=timeout)


def account_put(username: str, password: str, *, if_absent: bool = False,
                timeout: float = 30.0) -> api.AccountWritten:
    """Create the account or change it. Answers `{username, created, session_salt}`.

    The password transits this process's memory (only the door is reachable) and is written nowhere here.
    `if_absent` asks hostd to refuse (409) rather than overwrite; the door sets it for a caller with no
    credential, which is anybody who can reach the first-run form.
    """
    return _answer(api.AccountWritten, "/v1/account", method="PUT", timeout=timeout,
                   body=api.AccountPut(username=username, password=password, if_absent=bool(if_absent)))


def account_verify(username: str, password: str, *, timeout: float = 30.0) -> api.AccountVerified:
    """`{ok, session_salt}`. 200 either way: a wrong password is not a wrong bearer."""
    return _answer(api.AccountVerified, "/v1/account/verify", method="POST", timeout=timeout,
                   body=api.AccountVerify(username=username, password=password))


def egress_hosts(*, timeout: float = 10.0) -> api.EgressHosts:
    """The model hosts the owner typed and whether the vault's proxy carries each (`hostd/proxylist.py`)."""
    return _answer(api.EgressHosts, "/v1/egress", timeout=timeout)


def egress_put(slug: str, url: str, password: str) -> api.EgressHosts:
    """Ask the vault to put `url`'s host on its proxy for `slug`. The vault checks `password` itself; it transits here and is kept nowhere."""
    return _answer(api.EgressHosts, f"/v1/egress/{slug}", method="PUT", body=api.EgressPut(url=url, password=password))


def egress_forget(slug: str) -> api.EgressHosts:
    """Take `slug`'s host off the vault's proxy. Asks nothing."""
    return _answer(api.EgressHosts, f"/v1/egress/{slug}", method="DELETE")


def connector_disconnect(slug: str, *, acknowledge: bool = False, only_if_last: bool = False) -> api.Disconnected:
    """Withdraw this connector's grant. 409 when the grant is shared and nobody said so.

    `acknowledge` says the caller was told which OTHER connectors this takes down (one OAuth client per
    vendor; Google revokes the whole consent); defaulting False means omission cannot destroy one.
    `only_if_last` withdraws only this consent's credential, revoking with the vendor only when no other
    consent on the account holds one. A dry run is `connector_withdrawal`.

    Refuses before asking when this instance does not own the boundary (`boundary_refusal`): there is one
    hostd per machine, so a throwaway instance would revoke the owner's real grant. Checked here, where both
    doors pass.
    """
    refusal = shared_boundary_refusal("disconnect")
    if refusal is not None:
        # 409, like hostd's own shared-grant refusal: "nothing revoked; here is what you have not
        # acknowledged".
        raise HostdRefused(str(refusal["hint"]), status=409, detail=refusal)
    flags = [name for name, on in (("acknowledge", acknowledge), ("only_if_last", only_if_last)) if on]
    query = "?" + "&".join(f"{name}=true" for name in flags) if flags else ""
    return _answer(api.Disconnected, f"/v1/connect/{slug}/disconnect{query}", method="POST", body=api.Ask())


def connector_withdrawal(slug: str) -> api.Withdrawal:
    """What withdrawing this consent with `only_if_last` would do, as a read that changes nothing: `{slug, connected, would_revoke_upstream,
    kept_for}`. A GET, so a throwaway instance may ask it where it may not withdraw (`connector_disconnect` refuses there)."""
    return _answer(api.Withdrawal, f"/v1/connect/{slug}/withdrawal")


# ------------------------------------------------- the boundary is not isolated ----
#
# A throwaway instance isolates its database, brains, proposals, audit and port, but talks to the SAME
# hostd, one per machine. A disconnect from it revokes the real grant (and every connector on the
# same OAuth client). The suite's autouse guard in `tests/conftest.py` points the boundary nowhere.


def is_shared() -> bool:
    """Is this instance talking to a credential boundary it did not choose?

    An address equal to the fallback means nobody pointed this process anywhere. Compared by host and port,
    not as a string: `localhost`, the IPv6 loopback and `host.docker.internal` all reach the same hostd.
    """
    here = urlsplit(base_url())
    theirs = urlsplit(DEFAULT_BASE_URL)
    return is_loopback(base_url()) and (here.port or 0) == (theirs.port or 0)


def shared_boundary_refusal(verb: str) -> dict | None:
    """The sentence a destructive connector verb gets from a non-prod instance, or None.

    A refusal, not a warning: a revoked grant needs the consent screen again for every connector on that
    client. Per verb, so reads and syncs keep working. The override is an environment variable, not a request
    flag: an HTTP caller must not be able to set its own guard off.
    """
    if os.environ.get(SHARED_BOUNDARY_ENV, "").strip().lower() in ("1", "true", "yes", "on"):
        return None
    if not is_shared():
        return None
    # `hint`, not `says`: `core/api/door.py`'s error handler keeps only `error`, `detail` and `hint`.
    # `boundary` below is for the CLI and tests, which read the dict.
    return {
        "error": "shared_boundary",
        "hint": (f"{verb} would act on the credential boundary at {base_url()} — one "
                 f"process per machine, shared with every other process on it including "
                 f"the one you use. A data directory isolates everything except this. Set "
                 f"{SHARED_BOUNDARY_ENV}=1 if you mean to revoke the real grant."),
        "boundary": base_url(),
    }
