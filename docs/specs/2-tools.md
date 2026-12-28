# 2 · Tools

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

What the model can reach for: built-in tools, plugins, skills and sign-ins. Terms: [glossary](../glossary.md).

**Owns:** `core/tools/` (`mcp.py` included), `core/plugins/connectors/` (the consent side of a sign-in),
`hostd/` credential custody (skills: [skills.md](skills.md); plugins: [plugins.md](plugins.md))
**Does not own:** whether a call is allowed (the gateway), how a call is chosen (the loop)
**Contracts:** none of its own; a plugin's are on [plugins](plugins.md)

---

## Where it is now

Three kinds of tool reach the model, under one naming convention the gateway polices alike:

- **Connectors** — the OAuth sign-ins a plugin needs (the Google Workspace consent). Custody is in `hostd`; core never
  holds a token and never sees one. Mail and calendar come through the plugin.
- **Plugins** — install, rooms and per-tool control are in [plugins.md](plugins.md). A plugin of the plugin store
  (`/policy/plugins/<name>/`) is offered from its pinned `tools.json` where its posture is not off, as
  `mcp__<plugin>__<tool>` (the spelling the sentinel, the ticket and the permissions screen read). Its server runs
  in a room the broker starts on the plugin's first call and stops when the turn ends, with only the access you
  approved; each call carries the sentinel's ticket (`core/tools/mcp.py`, `core/tools/mcp_session.py`). A plugin
  the owner gave a folder has a list, a search and a read pinned even
  in a run that holds other plugins' tools back, and no other plugin tool is pinned; a write to one of its read-only folders, and a `bash` command that names any of its folders or runs `find /`
  (the runner holds none), are refused before the sentinel is asked, so no card is filed for them (`core/tools/folders.py`).
- **Skills** — instructions the model reads when a task calls for one; how they are admitted is in
  [skills.md](skills.md).

## The decisions that bind this

**Custody stays in hostd.** The OAuth client may ship with the build; scopes stay narrow so the approval surface
stays small.

**No second pipeline** (ADR-004: a preset is data, never code). Nothing may own its own loop and issue its own tool calls: a second pipeline is a second
place a call can escape the gateway.

**A skill runs because somebody decided it should** ([skills.md](skills.md)): seeding never enables or grants.

## Known gaps

- `web_fetch` and `web_search` are performed by the guard's side (the sentinel and the edge), not by a
  plugin. A page is read by a reader model (`core/agent/pagereader.py`, the owner's
  `models.reader_class`) with no tools, memory or persona; the chat model sees the source, a data
  banner and the reader's capped answer, never the page.
- Channels other than Discord (Telegram, Signal, iMessage) are not built
  ([channels.md](channels.md)).

## How to prove it works

```
openassist connect             # connector status: what could be connected, what is
```
