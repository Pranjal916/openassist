# core.workload

The vocabulary a plugin's spec and a room share. `core.plugins` (the console's store) and `core.rooms` (the broker) both import it, and it
imports neither (`pyproject.toml`'s contracts), so the two domains agree on a spec without importing each other.

- `spec.py` — `RoomSpec`, the closed shape a caller asks a room to be, with `parse`; the name patterns both sides check (`NAME`, a
  workload's or a server's; `SECRET_NAME`; `ENV_NAME`); `Refused`, the broker policy's refusal, which `layout` raises too.
- `egress.py`, `lan.py` — what a room may reach: an exact host's rule (`problem`), the caps, and a host of the owner's own network pinned
  to an address.
- `trust.py` — a pinned certificate's variables, which the gate owns.
- `layout.py` — where each secret is in the room, and the checks every row is held to.
- `slots.py` — a folder slot's name grammar and cap (`MANY_MAX`).
- `fetch.py` — the URL a package's tarball is fetched from and its caps; the broker's parse of a fetch request is `core/rooms/domain/fetch.py`.
- `catalog.py` — the checked catalog's one reader: `config/plugins/checked/`, one file per entry and `_spaces.json`, in sorted order; the
  plugins' and the spaces' adapters both read through it, and a file's name is no part of its entry's digest.
- `canonical.py` — the one canonical JSON and its sha256: a spec's digest, a seal, a pin and a build key are each this hash.
- `toolspin.py` — the tools pin: a tool list as the server advertised it, made into the one hash a room is held to; the derived spec, the
  room's pin and the bridge's live check all come through it.
- `describe.py` — a server's own words as a card may show them: a tool's first line, a plugin's one-line `summary`, invisible characters
  dropped. The broker cleans what a server says it is for with it.

A change to `canonical` or to a field of `RoomSpec` changes a digest a stored spec is checked against: `tests/plugins/test_canonical.py`
and `tests/contract/` pin the bytes.
