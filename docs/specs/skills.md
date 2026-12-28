# Skills

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Terms: [glossary](../glossary.md).

A skill is a folder of instructions (a `SKILL.md` and its files, Agent Skills format) the model reads when a
task calls for it. A skill is trusted by the hash of its bytes, never by its name or publisher.

**Owns:** `core/skills/` (`registry.py`, `bundled.py`, `frontmatter.py`, `learn.py`, `learned.py`,
`draft.py`, `bundled/`), `core/agent/context/skillblock.py`, `core/agent/skill_ops.py`
**Does not own:** a plugin's install (`docs/specs/plugins.md`), the nightly review job
(`core/jobs/security.py`), the `skills` volume (`docs/reference/data-map.md`)
**Contracts:** none of its own: `SKILL.md` is [Agent Skills](https://agentskills.io/specification) as published

## Where it is now

**Sources.** `SOURCES` in `core/skills/registry.py` names `builtin`, `authored`, `imported` and
`bundled`; a plugin's skills register as `plugin:<name>` (`core/plugins/adapters/skills.py`). Installed
bundles live in the registry folder, `$OPENASSIST_SKILLS_DIR/registry` (the `skills` volume: the console
writes it, the agent mounts it read-only).

**Identity is content:** a sha256 over every file in the bundle (`bundle_sha256`). A rename is the same skill;
one changed byte is a new one. The nightly security job (`core/jobs/security.py`) reviews each new hash and stores the verdict in
`artifact_reviews`, against the hash.

**The gate** (`registry.gate`) loads a registered skill only when all four hold: it is installed and
enabled, it has an `ok` verdict, that verdict and its vulnerability re-check are not stale
(`security.verdict_max_age_secs`), and the namespace is granted it. Registering alone never enables: the owner's switch
(`PUT /skills/{sha}/enabled`, `core/api/v1/skills.py`) asks for the password, grants only what an accepted card
said loads and the daily check has not flagged (`core/skills/grants.py`), and Off always takes the grant back. A
plugin's skill is enabled at install only when its accepted card said it loads.

**Bundled skills** ship in `core/skills/bundled/<name>/` and are listed in `config/policy.json`'s
`skills` as `<name>@sha256:<hex>`. Their bytes must equal the pin or they are refused, naming both
hashes; no other source may take a bundled name, and they are never edited at runtime. `curate` holds
the memory curation prompts and `analyst` the security analyst's, each read from the bundle when its job builds a request. The recipes
copied from Hermes Agent (`llm-wiki`, `meeting-action-items`, `document-to-action-items`,
`email-inbox-triage`, `weekly-review-planning`, `songwriting-and-ai-music`) carry `default: off`: the pin
registers them, and they are offered only if the same list also names them plainly.

**Two shapes in a run** (`core/agent/context/skillblock.py`). A skill with `always: true` is injected whole
into every turn. Any other arrives as one line, its name and description (at most 1024 characters), and
the model calls `load_skill` for the body (`core/agent/skill_ops.py`). A skill that cannot be read is a
refusal, never a silence.

**Narrowing.** A bundled skill that declares `tools:` and is loaded in a chat turn limits the rest of
that run to those tools. It is refused at dispatch, not by editing the offered list, so the model's view
and the provider's prompt cache stay the same.

**Learned skills.** The nightly `skill-learn` pass (`learn.py`) turns a task that keeps succeeding into
one held `skill` proposal; accepting it (`POST /proposals/{id}/accept`, `learned.py`) registers the
draft as `authored`, not enabled.

**Plugin skills** are instruction-only: `scripts/` is left out and `allowed-tools` is rewritten to the
plugin's own tools. The bundle is read once by a handle that follows no link and installed from the
same bytes it was hashed from.

## The decisions that bind this

- Trust the content, never the publisher: the verdict is pinned to the exact bytes and never
  recomputed unless a byte changes.
- Enabling is a separate act from installing.
- Skills are vetted by reading, not sandboxed. A skill's scripts do not run.
- A bundled skill can only tighten a turn.

## Known gaps

- The six copied recipes and `analyst` ship `default: off`.
- The review is a static read (`core/jobs/security.py`); no model reviews a skill.
- The copied recipes name tools this product does not have (`read_file`, `web_extract`), which is
  why they ship off.

## How to prove it works

`tests/skills/test_skills.py`, `tests/skills/test_bundled.py`, `tests/skills/test_bundled_recipes.py`,
`tests/skills/test_plugin_skills.py`, `tests/context/test_skill_block.py`,
`tests/agent/test_skill_narrowing.py`, `tests/memory/test_curate_recipe.py` and
`tests/repo/test_notice_sources.py`.
