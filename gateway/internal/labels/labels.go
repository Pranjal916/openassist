// Package labels declares this gateway's taint: Label, a two-axis lattice of Integrity and
// Confidentiality, and Store, which tracks one Label per trace. The in-memory Store is this
// package's only implementation; durability comes in a later lane — see README.md.
package labels

// Integrity is the two-valued trust state: Trusted is the lattice bottom, Untrusted the top.
// Once anything untrusted joins, the join stays Untrusted — integrity only ever rises, never falls.
type Integrity int

const (
	Trusted Integrity = iota
	Untrusted
)

// Label is a trace's taint: an Integrity plus the set of private domains whatever carries it
// has read. The zero value is Trusted with no domains — the label nothing has raised yet.
type Label struct {
	Integrity       Integrity
	Confidentiality map[string]struct{}
}

// New returns a Label naming domains, Untrusted if untrusted is true and Trusted otherwise.
func New(untrusted bool, domains ...string) Label {
	l := Label{}
	if untrusted {
		l.Integrity = Untrusted
	}
	if len(domains) > 0 {
		l.Confidentiality = make(map[string]struct{}, len(domains))
		for _, d := range domains {
			l.Confidentiality[d] = struct{}{}
		}
	}
	return l
}

// Join is the least upper bound: Untrusted if either side is, and the union of both domain
// sets. Commutative, idempotent, and an upper bound of both operands — see labels_test.go.
func Join(a, b Label) Label {
	out := Label{Integrity: a.Integrity}
	if b.Integrity == Untrusted {
		out.Integrity = Untrusted
	}
	if len(a.Confidentiality) > 0 || len(b.Confidentiality) > 0 {
		out.Confidentiality = make(map[string]struct{}, len(a.Confidentiality)+len(b.Confidentiality))
		for d := range a.Confidentiality {
			out.Confidentiality[d] = struct{}{}
		}
		for d := range b.Confidentiality {
			out.Confidentiality[d] = struct{}{}
		}
	}
	return out
}

// Leq reports whether a is no more than b: a's integrity is not higher than b's, and every
// domain a carries, b also carries.
func Leq(a, b Label) bool {
	if a.Integrity == Untrusted && b.Integrity != Untrusted {
		return false
	}
	for d := range a.Confidentiality {
		if _, ok := b.Confidentiality[d]; !ok {
			return false
		}
	}
	return true
}

// Store is where a trace's Label lives. Raise always JOINS the label in — two raises on the
// same trace never lose either one — and Inherit is Raise(child, Get(parent)) by another
// name: a child's label is never less than its parent's.
type Store interface {
	// Raise joins l into trace's current label. An empty trace id is refused.
	Raise(trace string, l Label) error
	// Get returns a COPY of trace's current label, or the zero Label (Trusted, no domains) for
	// a trace nothing has raised. A caller may freely mutate what it gets back; it can never
	// reach the store's own state through it.
	Get(trace string) Label
	// Inherit joins parent's current label into child's. An empty parent or child id is
	// refused.
	Inherit(parent, child string) error
	// Release drops every named trace's label.
	Release(traces ...string)
}
