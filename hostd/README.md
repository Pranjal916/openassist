# hostd

The vault (`vault`), trusted in `docs/security.md`'s three zones: the only process that holds a
credential. Core asks it to attach one, and the credential never crosses back. It owns no routing, model
choice or memory.

Its routes, the custody rule (no custody row, no credential), the provider forwards and room secrets are on [The machine contract, "The vault (hostd)"](../docs/specs/3-gateway.md#the-vault-hostd).
`AGENTS.md` invariants 1–3 state the boundary.

**Every forward is recorded before it is sent** (`forwards.py`, in `spend.db`): the capability's trace, the agent's `X-OA-Span` (32 hex, else a 400; none is
`''` and is never proven), the slug, the route, the reservation (none for a free or on-machine call), then the proxy's answer to the CONNECT (`gate`), the
provider's status (or `unreachable`) and the timings. A row that cannot be written is a 503 with nothing sent; one whose update fails stays `pending`. The
header is on neither `PASSED` list, so it never leaves; the custody `get` row's `by` carries the span's first eight
(`turn:<principal>:<trace8>:<span8>:<METHOD> <route>`). No header value, body or key is in any column. Rows past 90 days are pruned on insert, at most hourly.
`GET /v1/forwards?trace=[&span=]` or `?since_ms=` (`full`, the console's, one of the two, at most 500 rows, `truncated` when cut: a window
keeps its newest) reads the record and writes no custody row; `core/security/keyproof.proof` says when it proves the key rode a call.

Tests: `tests/hostd/`, `tests/rooms/test_room_secrets_route.py`, `tests/connectors/test_google_consent.py`,
`tests/cost/test_hostd_spend.py`, `tests/security/test_key_proof.py`.
