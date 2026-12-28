# security

The written record of what this product's threat model must stop, and the registry every
wall cites by id.

- `attacks/` — the attack catalogue: every attack the design must stop, with its severity,
  where the attacker sits, the control that stops it, and the walls that pin it.

See `docs/security.md` for the ten rules and the three zones the catalogue is measured
against, and `docs/specs/seams.md` for the Python/Go seam contract the catalogue's own
harnesses are built on.
