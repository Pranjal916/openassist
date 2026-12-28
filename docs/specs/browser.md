# Browser

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Terms: [glossary](../glossary.md).

A headless browser the model drives on the sites a plugin lists, signing in with a password the owner saved and never shows the
model.

**Owns:** `config/plugins/checked/browser.json` and its tool list (`tests/plugins/tool_lists/playwright-mcp-0.0.85.json`)
**Does not own:** the room and the strike (`docs/specs/plugins.md`), the vault, the cards
**Contracts:** none of its own; the entry is held to `contracts/checked-list.schema.json`

## As built

```
"sign in to <site> with my saved password"
  model ── browser_type {target: e7, text: "SITE_PASSWORD"} ──► sentinel: a held Ask card showing target and text
hostd vault ── the value, at room start ──► ROOM: Playwright MCP + headless Chromium ──► its smokescreen ──► the listed site only
                                             swaps SITE_PASSWORD for the value inside the page
                                             Playwright redacts the literal; the broker strikes every spelling
  model ◄── "user=robin … [secret removed]"
```

**The engine.** `@playwright/mcp` (Apache-2.0), pinned by digest: the one engine with fill-by-name upstream and no model loop of
its own.

**The room.** Every plugin's hardened room (`core/rooms/adapters/recipe.py`), with 768 MiB. Its host list is the entry's, and
`config/policy.json`'s `egress_allowlist` names it too. How long the room
lives, and a tap landing in it, is [A room that lasts the chat](#a-room-that-lasts-the-chat).

**Vault fill.** The entry's one secret, `browser-site-password`, is Playwright's config file at `/run/secrets/browser.json`. It is
`optional`: until the owner types it hostd hands it empty, and only a sign-in fails.

**The strike** (`core/rooms/domain/answer.py`). The broker strikes every room secret from every answer, whatever upstream redacts: the
literal and its JSON, URL-encoded, HTML-escaped and base64 spellings, longest first, to `[secret removed]`.

**Positions.**

| Tools | Position |
|---|---|
| navigate, back, snapshot, tabs, close, resize, emulate media, screenshot (images omitted) | Allow |
| click, hover, drag, select, press key, handle dialog | Ask; the owner may set one site's to Allow |
| type, fill form | Ask, held (`ask_only`); the card shows target and text |
| evaluate, run code, network request(s), console, upload, drop, find, wait for: each can return the filled value | Off, held (`off_only`) |

A page read taints the turn like any plugin read.

## The walls

| # | Wall | Where |
|---|---|---|
| W1 | No spelling of the canary in an answer, the rooms journal or any log; the username typed beside it arrives | `tests/rooms/test_browser_walls.py`; `deploy/journey.py` (`assert_the_browser_fills_its_saved_password_and_nothing_carries_it`) |
| W2, W3 | A page that prints the password back, in any spelling, hands the model the marker | `tests/rooms/test_strike_spellings.py` |
| W4 | A page that sends the browser to an unlisted host is a deny row | `deploy/journey.py` |
| W5 | The Off tools stay off, whatever the settings say | `tests/plugins/test_browser_entry.py`, `gateway/internal/policy/pluginfile_test.go` |
| W6 | In Auto a fill still asks; unattended it is refused | `gateway/internal/policy/shipped_entries_test.go` |
| W7 | A site password under 8 characters (`MIN_LENGTH`) is refused: a shorter one is not struck | `tests/rooms/test_strike_spellings.py` |
| W8 | A page cannot add a tool: WebMCP is off, and drift stops a room whose list moves | `tests/plugins/test_browser_entry.py` |

Accepted: nothing checks that a fill's target is a password field (the held card and the one-site list are the control),
and the card's element words are the model's.

## A room that lasts the chat

Any plugin may keep its room for the chat; the browser does. A chat's tap resumes the run (`core/agent/loop/resume.py`) in the room its card was shown for.

- **Opt-in, sealed.** A server block may say `"session": "chat"`. It is `RoomSpec.keep`, in the digest only when set, so other plugins keep theirs.
- **Detach, not stop.** At a pause or a turn's end `Attached.close()` lets a kept room run. Stop, Remove and deleting the chat stop it.
- **Join.** `POST /v1/rooms` gains `X-Room-Chat`, sent only by a chat's own turn; a subagent or task gets its own room. The ticket is asked and spent as today, on this trace and digest. Then a live room with this plugin, chat, digest, tools and secret values, and no call in flight, takes this trace and is answered; else the stale one is stopped and a fresh one started. No Go or hostd change.
- **The card guarantee is untouched.** The resumed call still needs the sentinel's match against the tap, and a ticket on its arguments, this trace and this room's boot id. A changed tool, host or secret is another digest: no join.
- **A dead room is said, never replaced under a tap.** The pause record keeps the room's id; the resume leg sends it as `X-Room-Expect`. If it is gone the broker answers `session_ended` and starts nothing, and the plugin is `down` for the turn: "The browser session this step was approved for has closed, so it did not run. Nothing was run anywhere else."
- **A new turn past the idle limit** gets a fresh room; its first answer opens "(a new session: the earlier one closed)".
- **A kept plugin's parked call is not run from a card.** `check_to_allow` refuses Allow before the tap is spent; `perform_here` refuses again.
- **Bounds.** Idle 600 s; 50 minutes with a secret; 2 kept rooms, the idlest stopped first. `--isolated` stays: the profile is memory.

```
turn 1  navigate, snapshot ─► room R (trace t1, chat c)     click ─► card; pause, R detached
tap     start {chat c, expect R}: ticket spent, R joined ─► click on t1 and R's boot id ─► the page
turn 2  start {chat c}: ticket on t2, R's trace := t2 ─► snapshot shows the same page
```

Accepted: the chat id is the agent's word; a hijacked agent holds every chat already, and each call needs its own ticket.

### An answer that leans on a failed step

- A result that failed, was refused, skipped or timed out reaches the model as "Failed step, not a source", unnumbered. A `[n]` on it is `invented`: the mark goes and the notice says so.
- A final reply the notice would open on is dropped once and asked again (`ASK_AGAIN`).
- O2: if it returns the same, the answer is folded under the notice ("Show what it wrote").

**Owner sees:** after Allow, the click and the new page; under the composer, "Browser open · closes after 10 min idle · Close"; a dead session as a Failed row.

## Not built

Owner-enrolled sites; a fill tool for password inputs only; take-over for 2FA and CAPTCHA; saved sessions; LAN sites; purchases and
sends, which need per-site action rows or a path-level door, since smokescreen sees hosts, not paths.
