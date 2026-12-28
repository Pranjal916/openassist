# Analyst · the security agent that reads the logs

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Terms: [glossary](../glossary.md).

**Contracts:** none of its own

Every night (05:50, a `config/schedule.json` row), and whenever you press it, one agent reads what the product
recorded about its own agents and flags what was out of place, with the evidence rows: a decision with no
principal, a vault read by the wrong actor, a job outside its window, a connector gone silent. It cannot be
talked to by another agent, writes nothing but findings, and never widens anything.

Built: Phase A (rules, `core/jobs/analyst.py`, `core/jobs/analyst_rules.py`), Phase B (the model as finder,
`core/jobs/analyst_b.py`), the weekly negative controls (`core/jobs/analyst_controls.py`), the store
`analyst_findings`, `GET /api/v1/analyst/findings` and `POST /api/v1/analyst/run`, and the card on Settings ›
Security (`/settings/security`, `/settings/security/analyst`). Not built: stage 2 (a finding's
`suggested_action` as a card you tap: pause a run, revoke a grant, disable a connector, drawn by the console
with a verb the sentinel already has) and stage 3 (acting on a fixed reversible set only where A and B both say
critical, each act a decision row undone with one tap; never send, delete, change policy, widen a scope or
write memory). The other security reviews are the static scan of dependencies, skills and MCP manifests
(`core/jobs/security.py`) and the critic (`core/security/critic.py`), which judges one action at a time.

## Why it cannot be turned

- It reads other agents' outputs only as fenced data; the digests carry row ids and short fields, never a
  tool's free text whole.
- It holds no credential and reaches no network.
- The sentinel enforces its scope (`analyst-read`) like any job's; its principal is `job:analyst`, T2.
- The labels lattice marks its output as derived from tainted rows; nothing it writes is trusted text.
- A finding never changes policy, grants, schedules, memory or a run.

The logs it reads already exist: the hash-chained audit JSONL (`gateway/internal/audit`), `events`, the vault
audit chain (`core/security/vault_audit.py`), `job_runs`, `memory_writes`, approvals and verify-chain results.
The analyst adds no log; it adds the reader.

## Phase A as built

It runs as `job:analyst` (scope `analyst-read`: `audit_read`, `ntfy_post` and `recall_output`; `jobs.analyst` in
`config/policy.json` lists the one read and the one outbound) over the last `analyst.window_hours`. It writes
three tables (migration 110) and nothing else; a test runs it under an SQLite authorizer that refuses any other
write. Findings carry `{what, evidence, tier, suggested_action, source: "A"}` plus the rule id; evidence is row
ids (`decisions:<day>:<line>`, `job_runs:<id>`, `approvals:<id>`, `vault:<ts>:<mount>/<path>`,
`audit-chain:<break>`), or `schedule:<job>` for a job that left no row.

| Rule id | Tier | Reads |
|---|---|---|
| `chain-break` | critical (page 5) | `verify_chain`, the vault trail's break marker |
| `unknown-principal` | critical (page 5) | decisions: a principal no policy or schedule names (an owner-authored task is a schedule job; the sentinel's own rows carry none) |
| `vault-actor` | critical (page 5) | vault trail: a `get` by an actor the policy's `services.vault` table does not name (agent, console, edge, sentinel, with or without `/principal`), nor hostd, core or `cli:` |
| `job-outside-window` | warning | `job_runs`: an untapped run started past its job's `catch_up_grace_min` |
| `repeated-denials` | warning | decisions: two or more refusals under one trace |
| `connector-silent` | warning | `job_runs`: a connector job with no ok in `analyst.silent_days`, or with no run at all while the scheduler would run it (connector connected, job on; evidence `schedule:<job>`) |
| `critic-overridden` | warning | `approvals`: a critic challenge you approved |
| `all-clear`, `day-summary`, `calls-summary`, `jobs-ran`, `digest-truncated` | note | what the others leave |

Only Phase-A criticals page: ntfy on an authenticated topic, priority 5 (4 for a rule not in `PAGE_PRIORITY`),
at most `analyst.pages_per_night` in one `analyst.window_hours`; the rest are findings with `page = 'capped'`,
and a critical already paged for the same rows is `repeat`. Warnings wait for the morning. The heartbeat is the
`analyst_heartbeat` gauge row, moved by every finished run and served as `heartbeat_ms`; an external dead-man
pager does not read it yet.

## Phase B as built

One call per run, in this process, no tool loop. `analyst_b.digests` builds five digests (`decisions`,
`job_runs`, `memory_writes`, `vault_audit`, `verify_chain`) from what Phase A read: row ids plus fields passed
through `analyst_rules._safe`, the newest `analyst.model_rows_max` of each, inline in the one user message as
`<digest>` blocks of JSON lines. The system message is the `find` section of
`core/skills/bundled/analyst/SKILL.md`, read through its sha pin in `config/policy.json` `skills` (a mismatch or
missing pin is Phase B unavailable); the skill is `default: off`, so no chat turn is offered it. The ask is
`core.memory.adapters.asker.ClientAsker`'s on the background role's model (the one curation uses), books
`metered.PURPOSES["analyst"]`, and the answer is the closed `analyst` kind of `core/memory/app/proposal.py`:

```
finding: { what, evidence: [row ids], tier, suggested_action, source: "A" | "B" }
```

Merging: a finding naming a row not in the digests is dropped; one above the highest Phase-A tier on its rows
(a note when no rule named them) is kept as `source = 'B'` with the model's tier (model-only is a mark, not a
tier; 110's `model-only` CHECK value stays and nothing writes it); one below is dropped and counted (the
narration-contradicts-A rate on its card); an equal one agrees. Model findings never page. The read
(`core/views/reads/analyst.py`) counts three tiers of rule findings plus `model_only`.

An ask that would not fit `agent.local_window_tokens` beside its `memory.caps.ask_tokens` answer (two characters
a token) is not sent, because Ollama cuts an over-long ask silently: the run records Phase B unavailable with the
size and names `analyst.model_rows_max`. Migration 112 stores per run `model`, `box_kind` (empty), `phase_b`
(`ok` or `unavailable: <why>`), `b_kept` and `b_lowered`; with no model or a refused skill the card says
"Phase A only ran: <why>".

## Weekly negative controls

`job:analyst-controls` (scope `analyst-controls-read`, no outbound; Sunday, after the nightly run) copies the
day's rows, plants a chain break and an unknown principal in the copy, runs Phase A (and Phase B) and stores one
`analyst_controls` row (migration 113): seeded, caught, missed. A fault is caught only by a finding of its rule
naming its own planted row, so a real critical cannot make a broken rule look healthy. The card shows `passing`
or `failing`. It writes no finding, page or heartbeat.

## Where each limit lives

`analyst.silent_days` (3), `analyst.pages_per_night` (3), `analyst.digest_rows_max` (5000, newest rows of each
log), `analyst.window_hours` (24) and `analyst.model_rows_max` (13: a busy day inside an 8192-token local window
beside the answer) in `config/policy.json`, each bounded by `analyst.bounds`. A missing or out-of-bounds value
refuses to start the scheduler, naming the key, and `window_hours` cannot pass what
`jobs.analyst.reads.days_back_max` lets the sentinel answer; every run reads them again, so a value broken while
the daemon runs fails that run alone, naming the key.

## Open

The exact ntfy topic and its authentication (E13.10); whether findings also land as a morning note; whether
stage 2 waits for the Agents screen (default: after).
