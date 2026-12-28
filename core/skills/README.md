# core.skills

What a skill is and the gate it passes; bundled skills pinned by hash. The rules (identity is content, the four conditions,
bundled pins, `default: off`, narrowing, learned skills) are on [docs/specs/skills.md](../../docs/specs/skills.md).

- `registry.py` — `root()` is `$OPENASSIST_SKILLS_DIR/registry` (compose: the `skills` volume, written by the console alone,
  read-only in the agent), else `<data>/skills`
- `bundled.py` — system skills in `core/skills/bundled/<name>/`; `read(name)` is the one pinned read
- `frontmatter.py` — the one `SKILL.md` frontmatter grammar
- `learn.py`, `learned.py` — the nightly `skill-learn` proposal (staged outside `registry.root()`) and its accept (registered `authored`, never enabled)

**Traps.** `bundled.read` reads every file once, hashes those bytes and parses the frontmatter and the
`<!-- prompt:NAME -->` sections from the same buffer: never add a second read. A symlink in a bundle, a non-string `tools:`, or
a registered row whose name later becomes reserved is refused. Policy `skills` entries are plain strings
(`<name>@sha256:<hex>`; the gateway loads `[]string`). Re-pin whenever a byte of a bundle changes: a mismatch blocks curation,
with no built-in copy to fall back to. A copied recipe's `source:` header must name a source listed in `THIRD_PARTY_NOTICES.md` (`tests/repo/test_notice_sources.py`).

**Tests:** `tests/skills/`, `tests/repo/test_notice_sources.py`, `tests/context/test_skill_block.py`,
`tests/memory/test_curate_recipe.py`, `tests/agent/test_skill_narrowing.py`.
