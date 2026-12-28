# Spaces · a part of your life, arranged from plugins you have

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

A space (Homelab, Work, Personal) is data: a name, an icon, blocks, suggested plugins, a memory area, watch rules and quick
asks. It runs no code, so it adds no trust path: it can only arrange tools the owner already installed and switched. A
**preset** is a starting arrangement chosen once at first run; it installs nothing by itself.

**Owns:** `core/spaces/`, `core/jobs/spacewatch.py`, `frontend/src/surfaces/spaces/`,
`frontend/src/kernel/ui/SpaceBlock.tsx`, `config/spaces/`
**Does not own:** installing (the plugin install card and accept), reading a tool (the agent, the sentinel and the broker).
**Contracts:** [`space.schema.json`](../../contracts/space.schema.json) (reference: [space](../reference/contracts/space.md))

How to write one: [Make a space](../extending.md#make-a-space).

## The interface

- **The manifest** is `io.openassist/space.json` in an Agent Plugin package, or an entry of the checked list
  (`core/spaces/adapters/checked.py`), or a template the build ships (`config/spaces/templates/`). Parsed closed (`core/spaces/domain/manifest.py`): an unknown key is refused at every level, and each
  size has a ceiling (at most 16 watch rules, 12 blocks, 12 plugins).
- **Install** is the plugin route: `POST /plugins/install` and the same card and tap. A package with a space and no
  `mcp.json` is a space-only package at a fixed `low` tier; its accept writes the space and skips the image, the room and
  the sentinel reload (`core/spaces/app/route.py`). Removing it removes the space and its watch results; its memory area
  stays.
- **The API** (`core/api/v1/spaces.py`): `GET /spaces`, `GET /spaces/{name}`, `GET /spaces/{name}/blocks`,
  `GET /spaces/templates`, `GET /spaces/presets`, `POST /spaces` (a draft from a template, then the one install card; a space with no plugin and no watch rule is made
  at once, with no card: `route.plain`),
  `PUT /spaces/{name}/layout`, `PUT /spaces/{name}/blocks`, `PUT /spaces/{name}/plugins`, `DELETE /spaces/{name}`.
- **Memory:** a chat in a space reads its area, Pinned and About you, and writes to its area.
- **Plugins** (`core/spaces/domain/reach.py`): a chat is offered its space's plugins, if it is in one, and those that work in every chat: a plugin
  no space names, or one the owner set so (`PUT /chat-plugins/{name}`). Another space's plugin is never pinned or listed first: `tool_search`
  lists it marked with its space, and a call to it waits on that space's card (`core/agent/spacehold.py`). A scheduled task's run and its
  spawned tasks keep every plugin. `GET /chat-plugins?space=` is the same reading, for the composer's line and a space's Plugins tab.
- **The area rule** (`route._free`, `_own_area`, `spacescope.owners`): a package or checked-list space takes a new area, refused if a space, seal or notes hold it;
  a sealed area opens only to the space that owns it by identity.

## Watch rules: reads only, two walls

The scheduler's tick runs due rules (`core/spaces/app/watch.py`): at most two a pass (`PER_PASS`), no second read once the
first took 30 s (`BUDGET_MS`), each rule no more often than its `every` (5 minutes to 24 hours), and a failing rule backs
off. The console decides; the agent calls, as a turn of the job `space-watch` (principal `job:space-watch`): the room is
started on the sentinel's ticket and the call is unattended, so an Ask is a refusal, never a card.

1. **Standing** (`core/plugins/adapters/reads.py`): a rule runs only while its tool is a declared read at Allow, checked
   at each run. A rule found off shows as off with its reason, and its stored result is deleted.
2. **The job's scope** (`config/policy.json`, `scopes.space-watch`): a room start and a plugin's declared reads, nothing
   else. A write, a send, an undeclared tool, the shell, the web and the notes are refused even under an Allow
   (`gateway/internal/policy/space_watch_test.go`).

Each read starts a room, writes two audit lines and a `rooms.db` row, and, for a plugin lent a secret, a vault read line.
A read spends no model money. A failing rule waits longer after each failure (`wait_s`, doubling to `BACKOFF_CAP_S`, reset by a
success), and one whose key is refused `PAUSE_AFTER` times in a row is paused until re-armed. A read in flight across a
reinstall is not kept.

## How the parts hold

- **Block sources** (`domain/manifest.py`) are three closed families, told by the key that names them: a watch rule (`from`,
  with a kit `Kind` and `columns` naming keys of the rule's last `structuredContent`; a tool that sends none is read from its
  text, a JSON object as it is and other text as `{"text": ...}`), a `feed` the console composes (`core/api/v1/spaces_feeds.py`;
  a `files-*` feed needs a space that reads folders), an `app` (`{name, open, says}`: a link out to a service that refuses to be
  framed; it reads nothing), or `waits` (`{on, says}`: reads nothing and says what it waits on). A refusal names the field,
  never the value.
- **The catalog** (`domain/catalog.py`) is the blocks the shipped templates carry, no second list; two templates naming one
  block id must mean the same block. `add` brings a block's rule, `remove` takes the rule when no other block reads it, `bind`
  and `unbind` name a plugin. The owner never writes a rule, a tool or its arguments. Customize writes into the space's own
  manifest (`app/arrange.py`), so there is no second store; naming a plugin neither installs nor removes it.
- **Block state** (`app/blocks.py`) is worked out at each read (`ready`, `stale`, `failed`, `waiting`, or `off` with no data),
  so a tool taken back shows no old result. An unreadable feed is `failed`, never an empty list.
- **A package's space** may not index folders (`files`, `files-*` feeds), name a template, or keep its notes in any area but its
  own name (`domain/packaged.py`); its area must be new, so installing never opens or changes a seal.
- **New space** (`app/draft.py`): `POST /spaces` keeps a draft for a day and installs through the plugins' one card and tap. A
  reserved name (`RESERVED`) or one an installed space or plugin holds is suffixed `-2` to `-9`. **Presets**
  (`app/presets.py`) remember the choice and ask for each space not held; they install and remove nothing.
- **Layout** (`app/layout.py`, `PUT /spaces/{name}/layout`) is a patch of `sealed`, `hide` (at most 32 ids, a block of the space
  or `asks:`) and `title` (one printable line, 1 to 40 characters); an unknown key is refused.
- **The wall:** `pyproject.toml` holds the layers, `ports.py` names only the domain, and plugins and memory are reached only
  through `core.plugins.ports` and `core.memory.ports` (`tests/architecture/test_spaces_imports.py`).
- **The pages** (`frontend/src/surfaces/spaces/`): only a feed's rows can open a path, a rule's never; a result and every
  sentence a rule says is a stranger's and is drawn through `Shown`.

Tests: `tests/spaces/`, `tests/api/test_space*.py`, `tests/plugins/test_reads.py`, `tests/tools/test_watchread.py`,
`tests/jobs/test_spacewatch.py`, `frontend/e2e/space.spec.ts`, `frontend/e2e/watch.spec.ts`.

## State

`spaces` (migration 121): one row per installed space, until removed. `space_watch_results` (migration 124): one row per
rule, overwritten each run, no history; a result over 64 KiB is stored as a failure, an error sentence is cut at 2 KiB, and a
failed run keeps the last good result beside its error (the block reads stale). `plugin_everywhere` (migration 164): one row per plugin the owner
set for every chat, kept until set back. `space_layouts`: the owner's hidden blocks
and title, gone with the space. `space_drafts`: a requested space for one day. No model reads a watch result.

## Not built

- No mapping language: a block reads the result's keys as they are.
- A room cannot reach a LAN host unless the owner tapped that exact host on the install card ([plugins](plugins.md),
  "The LAN exception"); a Homelab block that needs one says what it waits on.
