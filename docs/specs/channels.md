# Channels

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Terms: [glossary](../glossary.md).

A channel lets you talk to the assistant from a chat app in the same conversation: the same sessions, the
same Stop, and a message sent while it works steers the run. Setting one up: [Discord](../manual/discord.md),
[Telegram](../manual/telegram.md) (DMs only, `Limits.threads` off).

**Owns:** `core/channels/` (a feature package: `ports.py`, `domain/`, `app/`, `adapters/`),
`core/api/v1/channels.py`, the vault's half `hostd/routes/channels.py`
**Does not own:** the conversation and its turns (the loop), the platform token (hostd's vault),
approvals (the gateway; cards are decided in the browser only)
**Contracts:** the adapter port `core/channels/ports.py`, the suite `tests/channels/contract.py` and the rows (reference: [channels](../reference/contracts/channels.md))

## Where it is now

One adapter per platform sits behind `ports.Channel` in the `channels` service: hostd lends it the tokens, and
its smokescreen lets it reach the platforms' hosts alone. The console reaches it by hop; the agent never does.

```
platform ─► adapter ─► intake (owner check, dedupe, ring) ─► GET /v1/channels/events ─► pump (owner check again) ─► chat door
   ▲                    channels: app/host.py, service.py          console: client, app/pump.py            │
   └──── adapter ◄── POST /v1/channels/do ◄── remote channel ◄── app/render.py (stream by edit) ◄── turn frames ◄────┘
```

- **Inbound.** The adapter maps a platform event to a typed `inbound` shape for the intake
  (`app/intake.py`), which keeps the last 256 events in memory only. The console's pump (`app/pump.py`)
  checks the owner again and gives the words to the chat door (`adapters/door.py`), which steers the running
  turn or starts a new one, as the browser does.
- **Outbound.** Turn frames are rendered back by editing one message (`app/render.py`,
  `domain/pacing.py`). A long answer is split at the platform's limit with code fences kept whole
  (`domain/split.py`); past eight pieces it goes as one `answer.md` file (`app/deliver.py`).
- **Sessions.** One session per DM or per thread; a top-level channel message opens a thread first;
  `/new` starts a new DM conversation (`domain/session_key.py`, `domain/commands.py`).

## The decisions that bind this

| Rule | Where |
|---|---|
| Only the enrolled owner id is obeyed, and only in the owner's DM or an enrolled channel (or a thread under one) of the enrolled server; not a bot or a webhook. With no owner enrolled, nobody is obeyed. Ids only, never display names | `domain/authority.py`, applied in the service by `app/intake.py` and again in the console by `app/pump.py`; import-linter keeps adapters from reaching it |
| The owner's words reach a turn from the pump's memory, marked `owner_typed`, never from a database row the agent could write | `app/pump.py`, `adapters/door.py` |
| An event is kept once, keyed by its chat; a redelivery or a second press on a card is dropped. Non-owner events are counted by reason, never kept | `domain/inbound.py`, `app/intake.py` |
| After a service restart the console reads the new run from its first event (`Cursor.epoch`); anything that arrived while it was down, or sat unread in the memory-only ring, is lost | `app/intake.py` |
| An edit goes at most once per `min_edit_s` (1 s for Discord); three rate limits stop edits and the end sends only the tail. A rate limit is waited out up to 60 s in all, then reported | `domain/pacing.py`, `domain/ratelimit.py`, `app/stream.py` |
| Nothing goes to a place the binding did not enrol: the service refuses it as `forbidden` before any adapter runs | `domain/authority.py`, `app/host.py` |
| The hop is versioned (`domain/wire.py`); another build's shape is refused whole, and an event that does not decode is counted and skipped | `domain/wire.py`, `app/pump.py` |
| Only typed words are the owner's text; a quote counts as outside text, and a file is named, not read | each adapter's mapping |
| Enrolment is done only from the signed-in browser, because the enrolled user id is who the bot obeys; an API token cannot do it | `core/api/v1/channels.py` |

Discord's adapter is `adapters/discord.py` over a `Transport`; `adapters/discord_sdk.py` is the one importer of
`discord.py`, and its `HOSTS` are its egress list. `adapters/loopback.py` is the test double, never registered.

## Known gaps

- Approvals are decided in the browser only; a run that stops for you says so in the chat and waits.
- A message sent while the service was down is not answered (no backfill).
- Your chat account is outside these walls: someone signed in as you on the platform can talk to the
  assistant as you.

## How to prove it works

`tests/channels/contract.py` is the suite every adapter passes; `tests/channels/test_contract.py` runs it over a
fake Discord (`tests/channels/discord_harness.py`) and the loopback. The owner check's walls are `tests/channels/test_authority.py`, `test_service.py` and `test_pump.py`;
the SDK mapping is `test_discord_sdk.py`.
