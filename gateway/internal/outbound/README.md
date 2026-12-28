# gateway/internal/outbound

The seam between the sentinel and the process that fetches from the open web. The sentinel decides
a fetch (`Fetch`, a GET) or a search (`Search`); the edge (`cmd/edge`) performs it. Not to be
confused with `gateway/internal/egress`, which answers host and address questions for the broker.

## The wire

- `Edge` is the sentinel's client. It mints a one-shot ticket bound to the exact call (`Grants`,
  over `internal/ticket`), posts it to the edge's `/v1/fetch` or `/v1/search`, and keeps the
  fetch open as a session so the edge can ask about each redirect.
- The edge spends the ticket at the sentinel (`/v1/edge/redeem`, through `Sentinel`) before it
  dials. For a fetch it asks `/v1/edge/redirect` for every redirect target; a search's redirects stay in the edge, where the broker refuses any that leave the search host. A missing, spent, expired or
  mismatched ticket, or a redirect question outside an open fetch, is refused.
- A `fetch_source` download answers as frames (`frames.go`: head, data as it arrives, tail), through
  the edge and on from the sentinel to the agent, so no hop holds a tarball whole.
- Both ends run over hop sockets (`hops.DialVerified`); the sentinel admits the edge's uid onto
  those two routes and no others (`server.edgeGate`).

## Limits

`config.go` holds the `edge` block of `config/policy.json` (the owner's bounds, required) and the
`OPENASSIST_EDGE_*` knobs clamped by them. A missing, invalid or over-bound value refuses to start
and names its key. The edge re-reads on SIGHUP and the sentinel's `/reload` refuses a changed bound.

## Test-side

`outboundtest.InProcess` runs the broker in the test process behind the same interface; no production package may import it, so the sentinel binary does not link the broker.
`outboundtest.Fake` answers canned results; `layering_test.go` refuses a production import of it.
