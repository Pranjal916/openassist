---
last_reviewed: 2026-09-28
---

# Chat

Where you drive OpenAssist. Every turn is compiled, routed, metered and traced, and an irreversible action pauses
in the conversation instead of happening.

## conversations

The left column: new conversation, rename inline, delete in two taps (the second names what it deletes). A
conversation is a URL: `/chat/<id>` can be sent to yourself, and a reload puts you back in it.

## the model picker

**You pick the model.** The first row is **Auto**: the chain Settings names, in order; the first
member that can answer does. Below it, one row per chain member with its live health. A pick set before the chain
changed stays visible instead of silently becoming Auto.

**The turn names the model that actually ran**, beside the answer. A model its provider cannot reach ends the turn
with the reason, never with another model's answer.

## remember and forget

Start a message with **Remember this:** and it is kept in today's note before the answer is written; start one with
**Forget** and the claims that say it are struck through. The answer says what was done. A new conversation reads
`MEMORY.md` and the lines that match its question ([memory](data.md)).

## reading a turn

A turn sends frames:

- **accepted**: the door took your message and gave it an id. **queued**: it waits its turn.
- **routed**: the loop chose a tier and a model. **span**: a unit of work began (a model call, a tool, a task).
- **delta**: a chunk of the answer. **waiting**: the run is parked on an approval card.
- **done**, **error** (what broke is in the trace), **lost** (the run died and could not be recovered).
- **resumed**: a paused or failed turn re-entered at routed. **subagent**: a background task spoke.

Under the frames are five steps: **compile** (your goal becomes an intent), **route** (a
tier is picked), **retrieve** (memory hands the model a bounded block), **execute** (model and tool calls, every
effect past the gateway), **ledger** (every call leaves a row). A task cannot launch its own tasks: the gateway
refuses it. A **waiting** turn is not stuck: it is parked
and resumes, running the held call, the moment you decide.

Under each answer is a short trace, one line per thing that happened:

- The route: namespace and tier, the model, `local` or `cloud`, and which routing rules fired.
- One line per model or tool call: tokens in and out, tokens from cache, cost, latency. A denied call is red and
  says `DENIED`.
- What the turn cost. A model on this machine reads $0.00 ([the numbers](the-numbers.md)).

"How this was answered" on any past message opens the full span tree in [runs](runs.md).

## when a turn pauses

```mermaid
flowchart TB
    CALL["a tool call's effects<br/>look risky"] --> GW["the gateway holds it"]
    GW --> FILE["an approval card is filed<br/>sealed: what you see is<br/>what you'd allow"]
    FILE --> PARK["the run parks"]
    PARK --> YOU{"only the owner decides"}
    YOU -->|Approve| GO["held call executes<br/>run resumes"]
    YOU -->|Deny| CLOSE["the run closes<br/>the held act never runs"]
    YOU -->|silence for 24h| EXP["expired<br/>reads as a refusal"]
    PARK -->|run finished<br/>while waiting| MOOT["moot: kept as history<br/>never shown as a question"]
```

- **Only you clear a card**: tap it in Chat (or `openassist approve`). A grant is per call; a task does not
  inherit its parent's yes.
- **The card cannot lie.** It carries a seal over exactly what would run; if what
  is shown and what would run differ, deciding is refused. An amendment you make is hashed too.
- **Deny** closes the run; the held act never runs.
- **Timeout**: after 24 hours a pending card closes as
  **expired**, which reads as a refusal everywhere. A card whose run already ended is *moot*: visible as history
  for a day, never offered as a question.

A **Paused:** line in the thread, where the pause happened, shows the actual command, never the tool's name ("Bash"
would ask you to authorise a category). The card (Allow once / Allow for this task / Deny) opens in a sheet above
the composer, and the run resumes from where it stopped once you decide.

## stopping and retrying

**Stop** appears while a turn runs and cuts the stream at your end; the run's budget and wall-clock caps still bound
anything already in flight. A failed turn gets **retry this turn**.

## scrolling

The view follows the answer only while you are at the bottom. Scroll up and it stops; **↓ jump to latest** puts you
back.

## when it looks wrong

- **The composer is disabled**: a turn is still running. Press stop.
- **"model list unavailable"**: not fatal; send anyway, and the server resolves an unknown name to
  `openassist-auto`.
- **The answer is a ⛔ line**: the router refused before spending anything; the reason is in the line (usually a
  namespace that cannot reach the tier the task needed).
- **Your prompt appears twice**: reload, and report it if it repeats.
