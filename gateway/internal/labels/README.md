# gateway/internal/labels

`Label` is this gateway's taint: `Integrity` (`Trusted` or `Untrusted`) plus
`Confidentiality`, the set of private domains whatever carries the label has read. `Join` is the
least upper bound: `Untrusted` if either side is, the union of both domain sets. `Leq` is "no more
than": not more untrusted, and every domain the left side carries, the right side also carries.

`Store` is `Raise(trace, label) error`, `Get(trace) Label`, `Inherit(parent, child) error`
and `Release(traces...)`. `Raise` always *joins* the label in — two raises on the same trace
never lose either one — and `Inherit` is `Raise(child, Get(parent))` by another name: a
child's label is never less than its parent's. `Get` always returns a **copy**: mutating what
it hands back (deleting a domain, say) can never reach into the store and lower a label
nothing `Raise`d it down to.

## Implementation

`MemStore` is in-memory, process-lifetime only, safe for concurrent `Raise`/`Get`/`Inherit`
calls on the same trace. Durability is the taint ledger, read through `policy.LabelOf`: its
Integrity is exactly `policy.TraceTainted` and its Confidentiality is the domains of the
trace's live ledger rows, so a restart, the 20-minute expiry and `InheritTaint` at spawn all
apply to a label as they do to taint. `Store` has no ledger-backed implementation: `Raise`
carries no tool, and this contract refuses empty ids the ledger accepts.

## Not wired as a seam

Only `policy` imports this package. It is not in `docs/reference/seams.json`: the only second `Store` is
`labels_test.go`'s `brokenStore`, a negative control.
