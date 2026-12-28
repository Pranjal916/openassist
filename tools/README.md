# tools

Developer and CI tooling that checks claims about the product: never the product itself, and never something the
running stack imports. Each script's header or docstring is its contract.

- Benches, soaks, parity and the rest: [`docs/maintainers/README.md`](../docs/maintainers/README.md), "Tools outside `make check`".
- CI: [`docs/maintainers/README.md`](../docs/maintainers/README.md), "Where checks run".

A new tool gets its own folder here. Its test is one smoke on a tiny fixture, plus the walls
that guard a secret, a privacy property or a gate.
