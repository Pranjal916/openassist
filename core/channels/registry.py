"""The chat channels this build ships, one row each: what the channels service runs and Settings draws and what the owner is told. Pure data over `domain/`.

A row names its adapter and its test harness by import path (`module:attr`), resolved by the channels service and the suite alone, so this
module imports no adapter and the console and hostd can read it. Three lines a row implies stay hand-written, each held by a test that names
it when it is missing: the row's hosts and globs in `config/smokescreen/channels.acl.yaml` (`tests/deploy/test_smokescreen.py`), and its
`vendor` as an adopted id in `config/vendors.json` whose package is a `pyproject.toml` dependency (`tests/channels/test_registry.py`). Nothing
writes those files from here: code that writes the egress list could widen it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from core.channels.domain.platform import Limits

__all__ = ["CHANNELS", "DISCORD", "ID", "MAX_TOKEN", "TELEGRAM", "ChannelRow", "Field", "available", "entry", "row"]

#: An id of a row that names no `ids` pattern, and of a platform with no row (a test double's).
ID = r"[A-Za-z0-9_.:-]{1,128}"
#: The longest token taken: a bot token is under a hundred characters; Slack's pair, a few hundred.
MAX_TOKEN = 4096


@dataclass(frozen=True)
class Field:
    """One input of the enrol form: the token alone, a credential never drawn back. No id is typed: pairing names the owner and their place
    (`app/host.py`), and the vault entry holds them (`entry`)."""

    key: str
    label: str
    hint: str = ""
    placeholder: str = ""
    secret: bool = False


@dataclass(frozen=True)
class ChannelRow:
    """A platform. `adapter` is `module:make`, `make(proxy) -> Channel`; `harness` is the contract suite's harness class for it. `hosts`
    and `globs` are every host its client reaches; `card` is what the owner reads before they enrol; `manual` how to make the bot. `ids` is
    what an enrolment accepts for a user, server or channel id; `invite` the link that adds the bot to a server, from its `application_id`;
    `pair_link` a link that sends the bot a pairing code; `dm_only` a row whose bot answers the owner's DM and no other place."""

    platform: str
    title: str
    adapter: str
    hosts: tuple[str, ...]
    globs: tuple[str, ...]
    limits: Limits
    fields: tuple[Field, ...]
    card: str
    manual: str
    vendor: str
    harness: str
    ids: str = ID
    invite: str = ""
    pair_link: str = ""
    dm_only: bool = False


#: What the bot does in a server: view channels, send, attach files, read history, create public threads, send in threads. Nothing else.
_PERMISSIONS = sum(1 << bit for bit in (10, 11, 15, 16, 35, 38))

DISCORD = ChannelRow(
    platform="discord", title="Discord",
    adapter="core.channels.adapters.discord:make",
    # The API on discord.com, and the gateway, which a resume sends to a regional host (`gateway-us-east1-b.discord.gg`). Attachments
    # (`cdn.discordapp.com`) are not read in v1.
    hosts=("discord.com",), globs=("*.discord.gg",),
    # A message is at most 2,000 characters; an edit at most once a second keeps a stream under the per-channel bucket.
    limits=Limits(max_chars=2000, min_edit_s=1.0),
    fields=(
        Field("token", "Bot token", placeholder="Paste here", secret=True,
              hint="from the developer portal, Bot → Reset Token. It goes to the vault and is not shown again"),
    ),
    card=("Every answer in a Discord chat is sent to discord.com, and Discord keeps it. The bot obeys your user ID alone; approvals stay in "
          "this browser for now."),
    manual="docs/manual/discord.md",
    vendor="discord-py",
    harness="tests.channels.discord_harness:DiscordHarness",
    ids=r"\d{17,20}",                                       # a snowflake: a user, a server or a channel
    invite=f"https://discord.com/oauth2/authorize?client_id={{application_id}}&scope=bot&permissions={_PERMISSIONS}",
)

TELEGRAM = ChannelRow(
    platform="telegram", title="Telegram",
    adapter="core.channels.adapters.telegram:make",
    hosts=("api.telegram.org",), globs=(),
    # A message is at most 4,096 characters; about one message a second in a chat. A DM has no threads.
    limits=Limits(max_chars=4096, min_edit_s=1.0, threads=False),
    fields=(
        Field("token", "Bot token", placeholder="Paste here", secret=True,
              hint="from @BotFather: send /newbot, name it, copy the token. It goes to the vault and is not shown again"),
    ),
    card=("Every answer in a Telegram chat is sent to api.telegram.org, and Telegram keeps it. The bot answers your DM alone and obeys your "
          "user ID; approvals stay in this browser."),
    manual="docs/manual/telegram.md",
    vendor="python-telegram-bot",
    harness="tests.channels.telegram_harness:TelegramHarness",
    ids=r"-?\d{1,20}",                                      # a user's id is their DM's; a group's is negative
    pair_link="https://t.me/{application_id}?start={code}",
    dm_only=True,
)

#: The platforms this build runs. A new one is a row here, its adapter and its harness, plus the three explicit lines above.
CHANNELS: tuple[ChannelRow, ...] = (DISCORD, TELEGRAM)


def row(platform: str) -> ChannelRow | None:
    return next((r for r in CHANNELS if r.platform == platform), None)


def available(r: ChannelRow) -> dict[str, Any]:
    """What Settings draws for a platform: its title, card, manual, link templates and the form's field descriptors. Never a value."""
    return {"platform": r.platform, "title": r.title, "card": r.card, "manual": r.manual, "invite": r.invite, "pair_link": r.pair_link,
            "fields": [{"key": f.key, "label": f.label, "hint": f.hint, "placeholder": f.placeholder, "secret": f.secret} for f in r.fields]}


def entry(body: object, platform: str) -> dict[str, Any]:
    """What an enrolment holds, or ValueError naming the field (never its value) when it is not ids and one token. No `owner_id` holds the
    token alone, obeying nobody until a pairing names the owner. The channels service checks a PUT with it, and hostd again before it stores."""
    found = row(platform)
    ids = re.compile(found.ids if found else ID)
    if not isinstance(body, dict):
        raise ValueError("expected a JSON object")
    token, owner, scope, channels, dm = (body.get(k) for k in ("token", "owner_id", "scope_id", "channel_ids", "dm"))
    if not isinstance(token, str) or not token.strip() or len(token) > MAX_TOKEN or "\x00" in token:
        raise ValueError(f"token is required: the bot's token, 1 to {MAX_TOKEN} characters")
    if owner is not None and (not isinstance(owner, str) or (owner and not ids.fullmatch(owner))):
        raise ValueError("owner_id is your user id on the platform, or empty until you pair")
    if scope is not None and (not isinstance(scope, str) or (scope and not ids.fullmatch(scope))):
        raise ValueError("scope_id is the server's id, or empty for DMs only")
    channels = channels or []
    if not isinstance(channels, list) or not all(isinstance(c, str) and ids.fullmatch(c) for c in channels):
        raise ValueError("channel_ids is a list of channel ids")
    if channels and not scope:
        raise ValueError("a channel is enrolled in a server: scope_id is required with channel_ids")
    if found is not None and found.dm_only and (scope or channels):
        raise ValueError(f"the {found.title} bot answers your DM alone: scope_id and channel_ids stay empty")
    if dm is not None and not isinstance(dm, bool):
        raise ValueError("dm is true or false")
    return {"token": token.strip(), "owner_id": owner or "", "scope_id": scope or "", "channel_ids": sorted(set(channels)),
            "dm": True if dm is None else dm}
