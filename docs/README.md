# Documentation

Every page describes what is built today; when a page and the code disagree, the page is the bug. Read these in
order:

1. [How it works](how-it-works.md): the problem, the six parts, and one request end to end.
2. [Security](security.md): what a fooled model can and cannot reach, and what that costs.
3. [Decisions](decisions.md): why it is built this way, and what would change it.
4. [Extending](extending.md): add a plugin, skill, space, chat app or model provider.
5. [Operating](operating.md): install, back up, upgrade and recover your own copy.
6. [Glossary](glossary.md): the parts and terms, named once.

Using it: the [manual](manual/README.md), one page per screen. What is built and how well it is proven:
[`STATUS.md`](../STATUS.md).

Behind two doors, for people changing the code:

- [`specs/`](specs/): one page per part, close to the code, with its rules, walls and gaps.
- [`reference/`](reference/): pages a generator or a test holds to the tree, such as the
  [contract formats](reference/contracts/README.md), the [data map](reference/data-map.md) and the
  [security coverage](reference/security-coverage.md).

The maintainers' process and CI are in [`maintainers/`](maintainers/README.md).
