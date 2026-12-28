package capability

import (
	"errors"
	"time"
)

// KindPerform is the Kind of a capability minted to run one parked call, once, with no model: it is good for the room start of that call's
// plugin and for the call whose fingerprint is Only, and for nothing else (server/perform.go).
const KindPerform = "perform"

// Grant is who a capability was minted for and what it may do: Principal names the service that
// asked for the mint (svc:<hop caller>), Scope names an entry in policy.json's `scopes` block. An
// empty Scope is unscoped. The capability stores the scope's NAME and the server looks the entry up
// in the policy in force on every check, so a reload that changes or removes it applies at once.
type Grant struct {
	Principal string
	Scope     string
	// Kind and Only confine a capability to one parked call. Kind is KindPerform for such a capability and empty for every other; Only is the
	// fingerprint of the one call it may make. BOTH ARE CARRIED BY HAND in every place a Grant is built (bindGrantLocked, Store.Grant,
	// CheckWithRoot): an empty Only means unrestricted, so one copy missed turns a perform capability into a plain task capability without a
	// sound. The guard reads Kind, never "is Only non-empty", so a perform capability that lost its Only refuses everything.
	Kind string
	Only string
	// WithinParentOf is the parent scope a caller held Scope within before asking. bindGrantLocked
	// lets Scope differ from the parent's only when this equals the parent's scope as read under
	// its own lock, so a parent re-minted in between is not trusted on a stale check. Never recorded.
	WithinParentOf string
}

// ErrScopeLocked is BeginWith's refusal for a re-mint naming a scope other than the one the trace
// (or the parent it names) already carries: a scope is narrowed by a new trace, never swapped.
var ErrScopeLocked = errors.New("a trace keeps the scope it was first minted under")

// ErrPerformNeedsOnly is BeginWith's refusal of a perform capability that names no call: it would be a capability confined to nothing.
var ErrPerformNeedsOnly = errors.New("a perform capability names the one call it may make")

// Grant answers the principal and scope of a capability that Check would accept right now, under
// the same liveness rules and grace. ok is false for anything Check refuses. Kept beside Root.
func (s *Store) Grant(token string, grace time.Duration) (Grant, bool) {
	c, ok := s.CheckWithRoot(token, grace)
	return Grant{Principal: c.Principal, Scope: c.Scope, Kind: c.Kind, Only: c.Only}, ok
}

// grantOfLocked is the grant recorded for trace: its live turn capability's, else its lineage
// record's. Zero for a trace nothing records. Caller holds s.mu.
func (s *Store) grantOfLocked(trace string) Grant {
	if trace == "" {
		return Grant{}
	}
	now := s.clock()
	for _, e := range s.byTok {
		if e.traceID == trace && !now.After(e.expires) {
			return e.grant
		}
	}
	if l, ok := s.known[trace]; ok {
		return l.grant
	}
	return Grant{}
}

// bindGrantLocked settles the grant a Begin mints: the scope the trace already holds, else the one
// its named parent holds, else the one asked for. Asking for another scope than a recorded one is
// ErrScopeLocked. The principal asked for wins; with none given the recorded one is kept. Caller
// holds s.mu.
func (s *Store) bindGrantLocked(trace, parentTrace string, asked Grant) (Grant, error) {
	own, parent := s.grantOfLocked(trace), s.grantOfLocked(parentTrace)
	for i, held := range []string{own.Scope, parent.Scope} {
		if i == 1 && asked.WithinParentOf != "" && asked.WithinParentOf == held {
			continue
		}
		if held != "" && asked.Scope != "" && asked.Scope != held {
			return Grant{}, ErrScopeLocked
		}
	}
	scope := asked.Scope
	if own.Scope != "" {
		scope = own.Scope
	} else if parent.Scope != "" && !(asked.WithinParentOf == parent.Scope && asked.Scope != "") {
		scope = parent.Scope
	}
	principal := asked.Principal
	if principal == "" {
		principal = own.Principal
	}
	// Kind and Only are the mint's own: a re-mint of the trace as an ordinary capability is an ordinary one, and a perform mint is never
	// widened by what the trace held before.
	if (asked.Kind == KindPerform) != (asked.Only != "") || (asked.Kind != "" && asked.Kind != KindPerform) {
		return Grant{}, ErrPerformNeedsOnly
	}
	return Grant{Principal: principal, Scope: scope, Kind: asked.Kind, Only: asked.Only}, nil
}

// GrantOf is the grant recorded for trace (its live capability's, else its lineage record's); zero
// for a trace this store does not remember. A re-mint reads it to keep a job's principal.
func (s *Store) GrantOf(trace string) Grant {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.grantOfLocked(trace)
}
