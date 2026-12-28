"""hostd's JSON API, typed once: each non-streaming route's body and answer, written by hostd's routes and
read by `core/clients/hostd.py`. Here, below both, because core may not import hostd (`pyproject.toml`
layers); it imports only pydantic. Route paths live in `hostd.py`. Not here: forward/settle
(`hostd/routes/forward.py`), room secrets (`hostd/routes/roomsecrets.py`), and the consent callback.

Nothing here carries a credential back (`tests/repo/test_connector_custody.py`); `ClientSetup` and
`VaultPut` carry the browser's fields inward unnamed. A model dumps exactly the keys it was built from
(`_Wire`) and allows undeclared ones; an answer reads like a dict (`Answer`'s `Mapping` face), so no key is
required (`tests/hostd/test_api_models.py` pins that the routes write every one). The routes do not parse
bodies with these: a pydantic 422 echoes its input, here a password or key; `hide_input_in_errors` keeps a
value out of any validation error.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, model_serializer

__all__ = [
    "AccountPut", "AccountStatus", "AccountVerified", "AccountVerify", "AccountWritten", "Answer", "Ask", "AuditRow", "ChannelChecked",
    "ChannelDrained", "ChannelEnrolled", "ChannelEvents", "ChannelForgotten", "ChannelPairing", "ChannelSent", "ChannelsHeld", "ClientHeld",
    "ClientSetup", "ConnectStart", "ConnectStarted", "ConnectStatus", "ConnectorState", "Disconnected", "EgressHost", "EgressHosts", "EgressPut", "ForwardRow", "Forwards",
    "Health", "ModelsChosen", "ModelsChosenPut", "ModelsChosenRemove", "ModelsEnforce", "ProviderHeld", "ProviderKeyForgotten", "ProviderKeyPut", "ProviderKeyStored", "ProvidersHeld", "TrailHead", "VaultAudit",
    "VaultEntries", "VaultEntry", "VaultForgotten", "VaultHeld", "VaultPut", "VaultReplace", "VaultStored", "VaultTrail", "Withdrawal",
]


class _Wire(BaseModel):
    """What every body and answer shares: it dumps the keys it was given and no others, and a validation error never shows a value."""

    model_config = ConfigDict(hide_input_in_errors=True)

    @model_serializer(mode="wrap")
    def _as_built(self, handler) -> dict[str, Any]:
        dumped = handler(self)
        return {key: value for key, value in dumped.items() if key in self.model_fields_set}


class Ask(_Wire):
    """A request body the client builds. An undeclared key is refused, so a misspelt field fails in the caller."""

    model_config = ConfigDict(extra="forbid")


class Answer(_Wire):
    """A route's answer: an undeclared key rides along, and it reads as a read-only `Mapping` of the keys it holds."""

    model_config = ConfigDict(extra="allow")

    def keys(self) -> list[str]:
        held = self.model_fields_set
        return [key for key in (*type(self).model_fields, *(self.model_extra or {})) if key in held]

    def __iter__(self) -> Iterator[str]:  # a Mapping iterates its keys, not pydantic's `(name, value)` pairs
        return iter(self.keys())

    def __len__(self) -> int:
        return len(self.keys())

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self.model_fields_set

    def __getitem__(self, key: str) -> Any:
        if key not in self:
            raise KeyError(key)
        # An undeclared key is read from the extras: `getattr` would find a method first for one named `get` or `items`.
        return getattr(self, key) if key in type(self).model_fields else (self.model_extra or {})[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self[key] if key in self else default

    def items(self) -> list[tuple[str, Any]]:
        return [(key, self[key]) for key in self.keys()]

    def values(self) -> list[Any]:
        return [self[key] for key in self.keys()]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping) and not isinstance(other, BaseModel):
            return dict(self.items()) == dict(other.items())
        return super().__eq__(other)

    __hash__ = None  # type: ignore[assignment]  # equal to a dict, so unhashable like one


Mapping.register(Answer)


# ------------------------------------------------------------------------------------------------ connectors ----

class ConnectStart(Ask):
    """A consent flow's start. `redirect_uri` is the caller's own callback (absent: hostd's); `scopes` a part of the card (absent: all)."""

    redirect_uri: str = ""
    scopes: list[str] | None = None


class ConnectStarted(Answer):
    slug: str = ""
    url: str = ""
    expires_in_s: float = 0.0


class ConnectorState(Answer):
    """One connector in the status answer (`hostd/routes/connectors.status`): presence, its account and scopes, never a value.
    `reconnect` with `missing_scopes`, or `limited` with `not_granted`, each with `says`, only when the grant is not the card."""

    connected: bool = False
    connected_ms: int | None = None
    scopes: list[str] = []
    account: str | None = None
    reconnect: bool = False
    missing_scopes: list[str] = []
    limited: bool = False
    not_granted: list[str] = []
    says: str = ""
    client_configured: bool = False


class ConnectStatus(Answer):
    connectors: dict[str, ConnectorState] = {}
    refused_callbacks: int = 0


class Disconnected(Answer):
    """A withdrawn consent. `kept_for` only with `only_if_last`."""

    slug: str = ""
    revoked_upstream: bool = False
    kept_for: list[str] = []


class Withdrawal(Answer):
    """What a disconnect with `only_if_last` would do, and nothing done."""

    slug: str = ""
    connected: bool = False
    would_revoke_upstream: bool = False
    kept_for: list[str] = []


class ClientSetup(Ask):
    """A vendor's OAuth client to hold: the vendor, and the browser's fields beside it unnamed (the custody rail above), or `forget`."""

    model_config = ConfigDict(extra="allow")

    vendor: str


class ClientHeld(Answer):
    """Whether a vendor's OAuth client is held, never what it is. `forgotten` only for a `forget`."""

    vendor: str = ""
    configured: bool = False
    forgotten: bool = False


# ---------------------------------------------------------------------------------------------- the account ----

class AccountStatus(Answer):
    """The account: presence, the username and the salt a cookie is keyed on. Never the verifier."""

    exists: bool = False
    username: str = ""
    session_salt: str = ""
    updated: str = ""


class AccountPut(Ask):
    username: str
    password: str
    if_absent: bool = False


class AccountWritten(Answer):
    username: str = ""
    created: bool = False
    session_salt: str = ""


class AccountVerify(Ask):
    username: str
    password: str


class AccountVerified(Answer):
    """200 either way: a wrong password is not a wrong bearer."""

    ok: bool = False
    session_salt: str = ""


class Health(Answer):
    status: str = ""


# ------------------------------------------------------------------------------------------- provider keys ----

class EgressPut(Ask):
    url: str
    password: str


class EgressHost(Answer):
    """A model host the owner typed for one provider, and whether the vault's proxy carries it (its card is approved)."""

    slug: str = ""
    url: str = ""
    host: str = ""
    port: int = 0
    listed: bool = False


class EgressHosts(Answer):
    """`/v1/egress`: the owner's hosts; `copied` is whether this vault writes a copy for its proxy at all."""

    hosts: list[EgressHost] = []
    copied: bool = False


class ProviderKeyPut(Ask):
    key: str


class ProviderKeyStored(Answer):
    slug: str = ""
    stored: bool = False
    version: int | None = None


class ProviderKeyForgotten(Answer):
    slug: str = ""
    forgotten: bool = False


class ProviderHeld(Answer):
    """One provider in the held list: presence and metadata, never a value."""

    enrolled: bool = False
    version: int | None = None
    created: str = ""
    updated: str = ""
    custodian: str = ""


class ProvidersHeld(Answer):
    providers: dict[str, ProviderHeld] = {}
    mount: str = ""


# ------------------------------------------------------------------------------------------ chosen models ----

class ModelsChosenPut(Ask):
    """`[slug, model]` pairs the owner chose (`add`) or let go (`remove`), on an owner act in the console (rt-75)."""

    add: list[list[str]] = []
    remove: list[list[str]] = []
    #: Which owner act (`hostd/chosen.SOURCES`).
    source: str = ""
    #: A Models save: the record's settings pairs become exactly `add`.
    replace: bool = False
    #: A Models save's place in line (`core.inference.chosen._next_seq`): one not above the record's last is dropped.
    seq: int | None = None


class ModelsChosenRemove(Ask):
    """Pairs the owner let go whatever acts added them, or every pair of one provider (`slug`): one of the two."""

    pairs: list[list[str]] | None = None
    slug: str | None = None


class ModelsEnforce(Ask):
    """Refusing models the owner did not choose, on or off; on names each role's pairs (`hostd/chosen.ROLES`)."""

    on: bool
    roles: dict[str, list[list[str]]] | None = None


class ModelsChosen(Answer):
    """The pairs the vault holds as chosen, each with the acts that added it, and the forwarded calls it observed per (provider, model,
    the role the agent said, outcome)."""

    pairs: list[dict] = []
    observed: list[dict] = []
    #: Whether hostd refuses a turn's call for a pair not chosen (`hostd/chosen.enforcing`).
    enforce: bool = False
    #: The kept file of a record set aside since refusing was last turned on; refusing is off meanwhile.
    refilled_from: str | None = None


# ------------------------------------------------------------------------------------------------- the vault ----

class VaultPut(Ask):
    """One typed entry, forwarded unread from the browser (`kind`, `name`, the secret, and a plugin's `plugin` and `origin`), so it
    declares nothing: the route reads each field and refuses one that is not text with its own 400."""

    model_config = ConfigDict(extra="allow")


class VaultReplace(Ask):
    """The value to hold under a name in place of any. `plugin` and `origin` are sent together or not at all."""

    value: str
    plugin: str | None = None
    origin: str | None = None


class VaultStored(Answer):
    id: str = ""
    kind: str = ""
    service: str = ""
    stored: bool = False
    version: int | None = None


class VaultHeld(Answer):
    id: str = ""
    kind: str = ""
    service: str = ""
    held: bool = False
    version: int | None = None


class VaultForgotten(Answer):
    """Never a refusal for a name nothing holds: `forgotten` says which."""

    id: str = ""
    kind: str = ""
    service: str = ""
    held: bool = False
    forgotten: bool = False


class VaultEntry(Answer):
    """One held name (`routes/vaultmeta.entries`). `plugin` and `origin` only for a typed secret kept for a plugin."""

    id: str = ""
    service: str = ""
    kind: str = ""
    scoped_to: list[str] = []
    state: str = ""
    version: int | None = None
    created_ms: int | None = None
    last_used_ms: int | None = None
    plugin: str = ""
    origin: str = ""


class VaultEntries(Answer):
    entries: list[VaultEntry] = []


class AuditRow(Answer):
    """One custody row, picked field by field: no field could hold a value."""

    at_ms: int | None = None
    actor: str = ""
    action: str = ""
    path: str = ""
    kind: str = ""
    why: str = ""
    outcome: str = ""
    linked: bool = False


class VaultAudit(Answer):
    rows: list[AuditRow] = []
    lines: int = 0
    break_at: int | None = None


class TrailHead(Answer):
    """The custody trail's length and last line's hash; `at_hash` is line `at`'s, or None."""

    lines: int = 0
    head: str = ""
    at_hash: str | None = None


class VaultTrail(Answer):
    """The custody trail's head. None only from a hostd that predates the field."""

    vault_trail: TrailHead | None = None


# ---------------------------------------------------------------------------------------------- the forwards ----

class ForwardRow(Answer):
    """One forward (`hostd/forwards._row`): `gate` is smokescreen's answer to the CONNECT, `status` the provider's, `pending` or `unreachable`."""

    fwd: str = ""
    ts_ms: int = 0
    trace: str = ""
    span: str = ""
    slug: str = ""
    path: str = ""
    reservation: int | None = None
    gate: int | None = None
    status: str = ""
    head_ms: int | None = None
    end_ms: int | None = None


class Forwards(Answer):
    """The forward record, oldest first; `truncated` says more rows matched than came back."""

    forwards: list[ForwardRow] = []
    truncated: bool = False


class ChannelsHeld(Answer):
    """`GET /v1/channels`: the platforms this build runs, what is enrolled as ids and limits (never a token), and the drop counts. Each
    channel's shape is `core/channels/domain/wire.enrolled_out`, which the console's `core/channels/adapters/client.py` parses strictly."""

    platforms: list[str] = []
    channels: list[dict[str, Any]] = []
    drops: dict[str, int] = {}
    #: platform -> a pending pairing (`LocalHost.pairing`): seconds left and who sent the code. Never the code.
    pairing: dict[str, dict[str, Any]] = {}


class ChannelEnrolled(Answer):
    platform: str = ""
    stored: bool = False


class ChannelForgotten(Answer):
    platform: str = ""
    forgotten: bool = False


class ChannelDrained(Answer):
    """`POST /v1/channels/{platform}/drained`: whether a removed channel's client was staying for replies and has now closed."""

    platform: str = ""
    closed: bool = False


class ChannelChecked(Answer):
    """The bot as the platform names it after a connect (`wire.identity_out`); never the token."""

    platform: str = ""
    identity: dict[str, Any] = {}


class ChannelPairing(Answer):
    """A pairing code for the owner to send the bot, and its life in seconds."""

    platform: str = ""
    code: str = ""
    expires_s: int = 0


class ChannelEvents(Answer):
    """The events after the console's cursor (`wire.events_out`): the host's run, whether events were lost unread, and the events. The key is
    `events`, never `items`, which would shadow the `Mapping` face's `items()`."""

    epoch: str = ""
    gap: bool = False
    events: list[dict[str, Any]] = []


class ChannelSent(Answer):
    """One operation's result (`wire.sent_out`)."""

    ok: bool = False
    message: dict[str, Any] | None = None
    error_kind: str | None = None
    retry_after_s: float | None = None
    chat: dict[str, Any] | None = None
