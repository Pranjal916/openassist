# core.plugins

Admission for plugins: the block and package parse, the install and update cards, the owner's tap, and the plugin store
(`<policy dir>/plugins/<name>/{spec,tools,settings}.json`, written by the console alone). Layers: `domain/` (no disk, database
or network), `app/` (install, update, accept, removal, the owner's writes), `adapters/` (the store, the checked list, hostd,
the sentinel, the registry). Strictly typed and linted (`tests/architecture/strict_packages.json`).

The rules and their tests: [docs/specs/plugins.md](../../docs/specs/plugins.md) ("Install from the UI", "How each
tool call is mediated", "Rules by package"). Writing a plugin: [docs/extending.md](../../docs/extending.md#write-a-plugin). The spec's
shape: `contracts/workload-spec.schema.json`.
