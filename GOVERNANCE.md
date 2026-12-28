# Governance

**Today.** One maintainer decides what is merged and what the design is. No foundation, company or steering group.

**How decisions are made.** A change that binds the future is written down before code: in its `docs/specs/` page,
or as an issue that states the options and the choice. A decline goes in `config/vendors.json` with what would reverse it. The hard rules in `AGENTS.md` change only when a human edits them.

**Review.** There is one maintainer, so nothing here is reviewed by a second person. The maintainer reviews each pull
request against `docs/maintainers/REVIEW.md` and merges it, squashed, once CI passes and every review thread is
answered. An automated reviewer (a model, GitHub Copilot) may comment too; that is input, not approval. A security-path
change (`CONTRIBUTING.md`) gets a second pass at the same head from an automated reviewer that has not seen the first,
and both are on the PR. That is a second look, not a second person, and nothing in CI checks that it happened.

**If contributors arrive.** A contributor whose reviewed changes keep landing may be asked to join the maintainers team.
Then a security-path change needs a maintainer other than its author, and this page will say how disagreements are settled.
Nothing here is a promise of timelines, support or continued maintenance.
