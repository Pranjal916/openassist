# The checked catalog

Each file here is one plugin this build vouches for: `<name>.json` holds the entry whose `name` is `<name>`. The console offers each
one as `checked:<name>`. `_spaces.json`, when present, is the list of checked spaces. `core/workload/catalog.py` reads the directory
in sorted order of file names, and a file's name is no part of its entry's digest.

**Listed is not audited.** The list vouches for the pin and the declared reach, not for the server's code. Nobody here has read the
server's code; an entry says exactly which bytes run and what they may reach, and the install card shows that to the owner.

## The rules for an entry

- **Exact pin.** The image is pinned by digest (`oci`), or by an exact version with the lock's hashes (`npm`, `pypi`). There are no
  ranges and no tags. The entry also names the release it is checked at (`version` or `digest`).
- **One entry per PR.** A PR adds or changes one file, so a review reads one server's reach.
- **A bump is a new PR.** A new version or digest is a new review of the same file, never folded into other work.
- **Declared reach must match the server.** The block names every host, secret, folder and tool the server uses, and each tool's
  direction is what the tool does. A reach the server does not use is cut; a reach it uses and the block does not name is a refusal
  at run time, not a feature.
- **Named after its entry.** The file is `<name>.json` for the entry's own `name` (`tests/plugins/test_checked_catalog.py`).

The entry's shape is `core/plugins/domain/block.py` (`parse_entry`), and every host it names must be one the shipped
`config/policy.json` admits (`gateway/internal/policy/shipped_checked_test.go`).

## The default catalog and the homelab pack

The wizard and the Marketplace offer, by default, only the plugins anyone can run. An entry whose server reaches a host of the owner's own network
(`lan`) works only where that service runs, so it is the opt-in **homelab pack**: a default install lists none of it, nor a space template or preset
that brings one. This tree ships no pack entry, so every entry here is in the default catalog; the mechanism is kept for a plugin that reaches a host of the owner's own. The owner's lab file (`OPENASSIST_LAB_FILE`, `config/lab.example.json`) opts a plugin in by naming it; the Marketplace then shows it
folded under one group that says so, and the first-run steps never suggest it. A pack entry stays installable by name (`checked:<name>`). The pack is read off the entry (`core.workload.lan.pack`) and is no field of it, so the entry's parser, its
schema and its digest do not change. A space template that picks a pack plugin is in the pack too.
