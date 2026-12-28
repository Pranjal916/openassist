"""The console's doors to hostd for a plugin's secrets: presence (`Vault`), consent flow (`Connect`), withdrawal (`Grants`).

hostd holds every token and client and answers presence and URLs, never a value. A secret named like a consent
manifest is that consent's (hostd mints its access token); a `token` secret is typed into the room-secret mount.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.clients import hostd
from core.plugins.connectors import consent, manifest
from core.plugins.app import roomspec
from core.plugins.domain import levels
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.stored import Plugin
from core.plugins.ports import Consent, Grant, Unavailable, VaultUnavailable

__all__ = ["HostdConnect", "HostdGrants", "HostdVault", "NO_CLIENT_SAYS", "room_of"]

#: What the owner is told with no OAuth client here: set one in Settings, under Connected accounts.
NO_CLIENT_SAYS = ("Google sign-in is not set up on this machine yet. Set it up in Settings, under Account and connected accounts, and then sign in.")
NOT_ANSWERING_SAYS = "The part of OpenAssist that keeps your sign-ins is not answering, so signing in could not start. Try again in a moment."


class HostdVault:
    def __init__(self, status: Callable[[], Mapping[str, Any]] = hostd.connector_status,
                 entries: Callable[[], Sequence[Any]] = hostd.vault_entries) -> None:
        self._status, self._entries = status, entries

    def _live(self, secrets: Sequence[Secret]) -> tuple[list[Secret], Mapping[str, Any]]:
        """The `oauth` secrets among `secrets` and hostd's connector account; both empty when unaskable."""
        oauth = [row for row in secrets if row.kind is SecretKind.OAUTH]
        if not oauth:
            return [], {}
        try:
            live = self._status()
        except (hostd.HostdUnavailable, hostd.HostdRefused, ValueError, AttributeError, TypeError):
            return [], {}              # a 200 that is not JSON is `ValueError`; one that is not an object fails on `.get`
        return (oauth, live) if isinstance(live, Mapping) else ([], {})

    def _typed(self, secrets: Sequence[Secret], *, strict: bool = False) -> dict[str, tuple[str, str] | None]:
        """The `token` secrets the vault lists as held in the room mount, each with the plugin and source it is kept for.

        Unanswered: nothing for a page (`strict` False), `VaultUnavailable` for a check that must know."""
        names = {row.name for row in secrets if row.kind is SecretKind.TOKEN}
        if not names:
            return {}
        try:
            listed = self._entries()
            if not isinstance(listed, list):
                raise TypeError("not a list")
        except (hostd.HostdUnavailable, hostd.HostdRefused, ValueError, AttributeError, TypeError):
            if strict:
                raise VaultUnavailable("The vault could not be asked what it keeps, so nothing was done. Try again in a moment.") from None
            return {}
        return {name: (row["plugin"], str(row.get("origin") or "")) if isinstance(row.get("plugin"), str) and row["plugin"] else None
                for row in listed if isinstance(row, Mapping) and isinstance(name := row.get("service"), str) and name in names
                and row.get("kind") == "secret" and row.get("scoped_to") == [f"room:{name}"] and row.get("state") == "held"}

    def held(self, secrets: Sequence[Secret], plugin: str, origin: str) -> frozenset[str]:
        oauth, live = self._live(secrets)
        return (frozenset(row.name for row in oauth if _holds(live.get(row.name), row))
                | frozenset(name for name, kept in self._typed(secrets).items() if kept in (None, (plugin, origin))))

    def taken(self, secrets: Sequence[Secret], plugin: str, origin: str) -> frozenset[str]:
        return frozenset(name for name, kept in self._typed(secrets, strict=True).items() if kept != (plugin, origin))

    def kept(self, secrets: Sequence[Secret], plugin: str, origin: str) -> frozenset[str]:
        return frozenset(name for name, kept in self._typed(secrets).items() if kept == (plugin, origin))

    def forget(self, secrets: Sequence[Secret], plugin: str, origin: str) -> tuple[str, ...]:
        gone = []
        for name, kept in sorted(self._typed(secrets, strict=True).items()):
            if kept != (plugin, origin):
                continue
            try:
                answer = hostd.vault_forget("secret", name, plugin=plugin, origin=origin)
            except (hostd.HostdUnavailable, hostd.HostdRefused):
                raise VaultUnavailable(f"The vault could not forget {name}. It stays kept for {plugin} alone.") from None
            if isinstance(answer, Mapping) and answer.get("forgotten") is True:
                gone.append(name)
        return tuple(gone)

    def lapsed(self, secrets: Sequence[Secret]) -> frozenset[str]:
        oauth, live = self._live(secrets)
        return frozenset(row.name for row in oauth if isinstance(live.get(row.name), Mapping) and not _holds(live[row.name], row))

    def granted(self, secrets: Sequence[Secret]) -> frozenset[str] | None:
        oauth, live = self._live(secrets)
        held = [row for row in oauth if _holds(live.get(row.name), row)]
        return frozenset(str(scope) for row in held for scope in live[row.name]["scopes"]) if held else None

    def asked(self, secrets: Sequence[Secret]) -> frozenset[str] | None:
        oauth, live = self._live(secrets)
        held = [row for row in oauth if _holds(live.get(row.name), row)]
        said = [live[row.name].get("asked") for row in held]
        return frozenset(str(scope) for scopes in said for scope in scopes) if held and all(isinstance(scopes, list) for scopes in said) else None


def room_of(held: Plugin, status: Callable[[], Mapping[str, Any]] | None = None) -> roomspec.PluginRoom:
    """The room `held` makes, narrowed to the owner's grants, so a tool needing an ungranted scope is never shown or allowed.

    hostd is asked only for specs sealing scopes, by the status call the turn already makes; an unknown grant keeps every
    tool, and hostd's start is the wall."""
    room = roomspec.stored_room(held.spec, held.tools, held.settings)
    if not held.spec.tool_scopes:
        return room
    return room.within(HostdVault(status or hostd.connector_status).granted(held.spec.secrets or ()))


def _holds(live: object, row: Secret) -> bool:
    """Held: connected, kept, and no wider than the card (a wider grant carries what the owner never saw, and hostd
    refuses its room). A narrower grant is held, with the tools it lacks off."""
    if not isinstance(live, Mapping) or live.get("connected") is not True or live.get("reconnect"):
        return False
    granted = live.get("scopes")
    return isinstance(granted, (list, tuple)) and bool(granted) and {str(scope) for scope in granted} <= set(row.scopes)


class HostdConnect:
    """`redirect_uri` is this door's own callback on the origin the owner's browser reached it by (`connect._callback_uri`)."""

    def __init__(self, redirect_uri: str, start: Callable[..., Mapping[str, Any]] | None = None) -> None:
        self._redirect, self._start = redirect_uri, start

    def scopes(self, name: str) -> tuple[str, ...]:
        return manifest.consent_scopes(name)

    def levels(self, name: str, card: Sequence[str]) -> list[dict[str, Any]]:
        return levels.offered(manifest.consent_levels(name), card, manifest.consent_floor(name))

    def start(self, name: str, scopes: Sequence[str]) -> Consent:
        """The flow for the card's `scopes`, through the consent door: a link that asks for any other set is not handed out."""
        try:
            began = consent.begin(name, redirect_uri=self._redirect, card=scopes, start=self._start)
            return Consent(name, began.url, expires_in_s=began.expires_in_s)
        except consent.ConsentError as exc:
            return Consent(name, says=str(exc))
        except hostd.HostdRefused as exc:
            detail = exc.detail
            if isinstance(detail, Mapping) and detail.get("error") == "no_oauth_client":
                return Consent(name, says=NO_CLIENT_SAYS)
            said = detail.get("hint") or detail.get("error") if isinstance(detail, Mapping) else detail
            return Consent(name, says=str(said) if isinstance(said, str) and said else f"hostd refused ({exc.status})")
        except hostd.HostdUnavailable:
            return Consent(name, says=NOT_ANSWERING_SAYS)


class HostdGrants:
    """hostd's withdrawal for a removal, always `only_if_last`, so Google revokes only with the account's last consent.

    Never gated: withdrawing reach needs no approval."""

    def __init__(self, disconnect: Callable[..., Mapping[str, Any]] = hostd.connector_disconnect,
                 withdrawal: Callable[..., Mapping[str, Any]] = hostd.connector_withdrawal) -> None:
        self._disconnect, self._withdrawal = disconnect, withdrawal

    @staticmethod
    def _answer(ask: Callable[[], Mapping[str, Any]]) -> Mapping[str, Any]:
        try:
            answer = ask()
        except hostd.HostdRefused as exc:
            detail = exc.detail
            said = detail.get("hint") or detail.get("error") if isinstance(detail, Mapping) else detail
            raise Unavailable(str(said) if isinstance(said, str) and said else f"hostd refused ({exc.status})") from None
        except hostd.HostdUnavailable:
            raise Unavailable("the credential boundary is not answering") from None
        if not isinstance(answer, Mapping):
            raise Unavailable("hostd's answer was not a withdrawal")
        return answer

    def plan(self, name: str) -> Grant:
        got = self._answer(lambda: self._withdrawal(name))
        return Grant(got.get("connected") is True, got.get("would_revoke_upstream") is True, _slugs(got.get("kept_for")))

    def withdraw(self, name: str) -> Grant:
        got = self._answer(lambda: self._disconnect(name, only_if_last=True))
        return Grant(True, got.get("revoked_upstream") is True, _slugs(got.get("kept_for")))


def _slugs(raw: object) -> tuple[str, ...]:
    return tuple(str(slug) for slug in raw) if isinstance(raw, list) else ()
