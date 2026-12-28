# core.spaces

A space is a data package that arranges the plugins the owner already has for one part of their life: a name, an icon,
blocks, suggested plugins, a memory area, watch rules and quick asks. It runs no code, so it adds no trust path. Layers:
`domain/` (the closed manifest parse, the block catalog, a chat's plugin reach), `app/` (install route, watch runner, blocks,
Customize, drafts, presets, layout), `adapters/` (SQLite stores, the checked list, templates). Strictly typed and linted
(`tests/architecture/strict_packages.json`).

The rules, state and tests: [docs/specs/spaces.md](../../docs/specs/spaces.md). Writing one:
[docs/extending.md](../../docs/extending.md#make-a-space).
