---
last_reviewed: 2026-11-07
---

# Connectors

Outside accounts and what they may do. Mail and calendar come through the Google Workspace plugin, and a sign-in
the plugin needs is a consent here. Notes under `sources/` are somebody else's words: nothing a turn is handed as
memory reads them.

**Before any sign-in, the consent.** A connector cannot be connected without a consent file shipped with this build;
the sign-in runs through the vault, so the credential lands there, never in a room
and never with the agent. The plugin's room is handed an access token the vault mints when it starts, and it stops working an hour later.

## the three states

- **no OAuth client yet** — set it. The id and secret go straight to the credentials
  process and never come back.
- **a client and no consent** — Connect. Google's own consent screen opens in a new tab;
  cancelling is a normal outcome and stores nothing.
- **connected** — Disconnect, confirmed with the manifest's sentence on what it does. It deletes the stored
  credential and revokes the grant with the vendor once no other consent on the same OAuth client holds one.

## what a connector may do

Every consent carries a file and the screen shows it word for word, never a
paraphrase: what it can do (the sentence, then the OAuth scopes), the exact hosts, who holds the credential, and
what would need asking again.

The Google Workspace consent asks for `gmail.readonly`, `gmail.compose`, `gmail.send` and `calendar.readonly`: reading, drafts and
sending. Google lets the compose scope send too, so what keeps a send from happening unasked is the approval each plugin tool is
set to on the plugin's page, not the scope. Offering a wider scope would be a new consent shown again, not a settings change.

## from a terminal

`openassist connect` lists what could be connected and what is.
`openassist connect <name>` reads the consent card and connects; `--setup` prints what Google needs from you
first (once; a program cannot click consent for you); `--disconnect` revokes with the vendor and deletes the local
credential.
