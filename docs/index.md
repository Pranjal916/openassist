---
description: A self-hosted personal assistant built for the day the model gets fooled.
hide:
  - navigation
  - toc
---

<div class="oa-hero" markdown>

# OpenAssist

**A self-hosted personal assistant built for the day the model gets fooled.**

An assistant that reads your mail, web pages and plugin output reads text written by strangers, and no model reliably
refuses the instructions in it. OpenAssist assumes the model can be fooled and is built so that a fooled model still
cannot do much.

[Get started](get-started/install.md){ .md-button .md-button--primary }
[GitHub](https://github.com/selfhosted-agents/openassist){ .md-button }

Pre-release. One maintainer. MIT licence.

</div>

## Why it is different

<div class="grid cards oa-why" markdown>

-   :material-safe-square-outline:{ .lg .middle } **Keys stay in a vault**

    ---

    The model's process holds no API key; the vault adds the key on the way out.

-   :material-router-network:{ .lg .middle } **Every way out is a proxy**

    ---

    Model calls and plugins leave through proxies that pass only listed hosts; a web fetch leaves through one that refuses private addresses.

-   :material-gavel:{ .lg .middle } **A separate decider rules on every tool call**

    ---

    If the decider cannot be reached, the answer is no.

-   :material-gesture-tap-button:{ .lg .middle } **You approve the exact action**

    ---

    A risky call becomes a card showing the exact command, URL or message. Your tap approves that action and nothing else.

</div>

## How it works

```mermaid
flowchart LR
  you([Your browser]) --> console
  console --> agent["agent<br/>(the model's loop:<br/>no keys, no route out)"]
  agent -->|every tool call| sentinel["sentinel<br/>allow, ask you, refuse"]
  agent -->|model call| vault["vault<br/>holds the keys"]
  agent -->|shell| runner["runner<br/>no network"]
  sentinel -->|ticket| edge["edge<br/>fetch, search"]
  agent -->|plugin call| room["plugin room<br/>its own container"]
  vault --> p1[allow-list proxy] --> net((Internet))
  edge --> p2["proxy: public<br/>addresses only"] --> net
  room --> p3[its own proxy] --> net
  classDef model fill:#e5393526,stroke:#e53935,stroke-width:2px
  classDef rule fill:#1e88e526,stroke:#1e88e5,stroke-width:2px
  classDef proxy fill:#00897b26,stroke:#00897b,stroke-width:2px
  classDef plain fill:#9e9e9e1a,stroke:#9e9e9e
  class agent model
  class sentinel,vault,runner,edge,room rule
  class p1,p2,p3 proxy
  class you,console,net plain
```

**Red**: the model's loop. **Blue**: parts holding a rule. **Teal**: proxies.
The agent sits in the middle with no arrow of its own to the internet: every way out passes a part that holds the
rule, not the model. [How it works](how-it-works.md) walks one request through.

## What it does today

- Chats in a web UI with the model you choose: OpenAI, Anthropic, Ollama on the same machine, or any
  OpenAI-compatible endpoint you add and approve.
- Reads folders you grant, searches the web, and keeps its memory as Markdown notes.
- Runs plugins: community servers speaking MCP, the open standard for model tools; each tool set to Allow, Ask or Off.
- Pauses for you before anything irreversible.

How well each feature is proven (used live, tests only, or not working) is on the [Status](project/status.md) page.

## Try it

```sh
git clone https://github.com/selfhosted-agents/openassist.git && cd openassist
./install.sh
./install.sh doctor
```

Then open <http://127.0.0.1:8080>, make the account and add a model in Settings.
Needs Docker with Compose 2.20+; the [install guide](get-started/install.md) has the rest.

!!! warning "Honest limits"

    The boundary is Docker containers on a shared kernel, and a kernel or Docker escape defeats it. Some controls are
    heuristics, not boundaries. Walked on a clean Linux VM; not tried on Windows or macOS. Read
    [the security model](security.md) and [Status](project/status.md) before you trust it with anything.
