# Seams

> A spec, for people changing the code. Start at [how it works](../how-it-works.md).

Terms: [glossary](../glossary.md).

A seam is a place this tree can swap WHAT runs without touching WHO calls it. A seam is load-bearing only once a
second real implementation exists and something other than the seam chooses between them; a test fake alone
does not make one. `docs/reference/seam-graph.md`, generated from `seams.json`, lists the real ones; this page
is the shape each takes.

## The triad

A seam is four things, every one required:

1. **A declaration.** Python: a `typing.Protocol` (structural) or an `abc.ABC` (nominal). Go: an `interface`. It
   carries the types its methods use and a README stating what it promises, not how one implementation keeps it.
2. **Implementations.** At least two real ones, or the declaration is a plan. **The one exception**: today's
   single real implementation plus a genuine fake may be registered ahead of a second real implementation the
   plan of record names. A fake alone, with nothing named to follow it, does not qualify, nor does a negative
   control built to fail the contract on purpose (such a type stays unregistered, as `internal/attacks` does).
3. **Consumers that import only the declaration.** The caller names the `Protocol`/`ABC`/`interface` and its
   return type, never a concrete module: a consumer that imports `core.memory.adapters.inprocess` to call a
   `MemoryService` method has reached through the seam, and the next implementation breaks it silently.
4. **One composition root per process.** Exactly one place, driven by config or environment, decides which
   implementation a run gets, and every consumer uses what it hands back. Under item 2's exception
   `composition_root` names the one place a caller gets today's single implementation.

## Registered

- `MemoryService` (`core/memory/ports.py`): one real implementation, `core/memory/adapters/inprocess.py` (also
  its composition root), and the fake `tests/memory/fakes.py`: item 2's exception.
- `Sandbox` (`core/sandbox/contract.py`): `compose.py` and `host.py`, the fake `tests/sandbox/fake.py`, chosen in
  `core/sandbox/registry.py`.
- `Outbound` (`gateway/internal/outbound`): the edge client `client.go`, with `outboundtest`'s `InProcess` and
  fake for tests only (`layering_test.go` refuses a production import), chosen in `gateway/cmd/gateway/edge.go`.

Not registered: `gateway/internal/attacks`'s `TB` (`*testing.T` and a test fake, no second real one planned) and
`gateway/internal/labels`'s `Store` (its only other implementation, `brokenStore`, is a negative control).

## Registering one

Add a row to `seams.json` (`name`, `language`, `declaration`, `implementations` by file path, never a negative
control, `composition_root`), run `uv run python deploy/seam-graph.py` and commit the regenerated
`seam-graph.md` with it. `tests/architecture/test_seam_graph.py` fails on either drifting from the other, or on
a path `seams.json` names that the tree no longer has.
