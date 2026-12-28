// Package capability is the bearer minted for one TURN, not for the process that runs it.
//
// Doctrine rule 3: the sentinel never saw a process start, so the fixed bearers handed to
// every caller were good for as long as the process ran. A capability is good for as long
// as the turn is: minted at /turns/begin, checked at /turns/check, and refused once
// /turns/end's grace has passed. Modelled on internal/ticket and policy/rungrants.go — in
// memory only, so a restart ends every live one and a caller's retry gets a fresh decision
// rather than a stuck turn.
package capability

import (
	"crypto/rand"
	"encoding/base64"
	"errors"
	"fmt"
	"sync"
	"time"
)

// ErrDepthCeiling is BeginFresh's refusal when the parent's own recorded depth has already
// reached maxDepth: minting would let a chain of subagents mint each other past whatever
// ceiling policy sets, one generation at a time, with no step that ever asks again.
// Distinguished from the bare `fresh=false, err=nil` "already known" refusal so a caller can
// answer 403, not 409.
var ErrDepthCeiling = errors.New("a capability cannot mint a child past the depth ceiling")

// ErrScopeWider is BeginFreshScoped's refusal of a stated scope that is not within the parent's
// scope as the store holds it at the moment of the mint, or whose parent is no longer live then.
var ErrScopeWider = errors.New("a child may only narrow its parent's scope")

// ErrUnknownParent is BeginFresh's refusal when neither a live capability nor a lineage
// record names the parent.
var ErrUnknownParent = errors.New("a child capability needs a parent this store knows")

// DefaultTTL is RunGrantTTL's own number: a capability outlives nothing a run grant does
// not, and the two already share one wall clock. Also how long a trace stays KNOWN after
// a capability was minted for it (see knownUntil) — a window generous enough that a
// `/turns/child` racing a settle still sees the trace as claimed.
const DefaultTTL = 20 * time.Minute

// DefaultGrace is how long a capability keeps answering OK after /turns/end before it is
// refused — the window that lets a call already in flight land. Overridden by the
// deployment (OPENASSIST_TURN_GRACE_S; the journey sets 2s), never by this package.
const DefaultGrace = 5 * time.Second

type entry struct {
	traceID       string
	parentTraceID string
	// parentSpanID is the spawning call's own span — "" for a root (no parent at all).
	// depth is a root's 0, or its parent's own depth plus 1. Both are set once, at mint,
	// and never taken from a caller afterward — see bearerOrCapability and BeginFresh.
	parentSpanID string
	depth        int
	// rootTraceID is the ORIGINAL TASK this capability descends from: a root's own trace,
	// or the root its parent was recorded with. Set once, at mint, under the store lock —
	// never from a caller — and what the audit queue is keyed by (see rootOfLocked).
	rootTraceID string
	expires     time.Time
	// grant is who this capability was minted for and the named scope it may act inside (grant.go).
	// Set once, at mint, under the store lock, and copied by every capability minted from it.
	grant Grant
	// endedAt is the zero time while the turn is live. Set by End; Check keeps answering
	// OK until `endedAt + grace`. CheckLive — /turns/child's own gate — treats ANY set
	// endedAt as not live, grace or not: minting a child is new work, and a trace that has
	// already been told it is over does not get to start more.
	endedAt time.Time
}

// lineage is what this store remembers of a trace once it is known, independent of
// whether a live capability still exists for it — the parent span and depth a trace was
// first minted with (always via BeginFresh, for a subagent), so a resumed leg's own
// re-mint (plain Begin, a trusted caller's act) recalls them rather than starting the
// trace over as an unparented root.
type lineage struct {
	until        time.Time
	parentSpanID string
	depth        int
	rootTraceID  string
	// grant is remembered with the lineage so a re-mint after the live capability is gone still
	// carries the scope the trace was first minted under (grant.go).
	grant Grant
}

// Store is every capability this gateway has minted and not yet forgotten.
type Store struct {
	mu    sync.Mutex
	byTok map[string]*entry
	// known is every trace a capability was EVER minted for, live or not, until its own
	// lineage.until — the record `/turns/child` (by way of BeginFresh) checks to refuse
	// minting a capability for a trace that is not a fresh one, however that trace's own
	// capability ended up forgotten (expired, or the map simply swept). Independent of
	// byTok on purpose: an attacker's whole play is to ask for a trace AFTER its real
	// capability is gone.
	known map[string]*lineage
	// minted is every trace a capability was EVER minted for and until when: the
	// window the standing bearer is refused that trace's name in (Minted). Kept apart from
	// known because known's window is a capability's, and this one is a task's — a grant a
	// live run holds outlasts the capability that was minted beside it.
	minted       map[string]time.Time
	mintedWindow time.Duration
	clock        func() time.Time
	// afterFreshnessCheck, when set, is called once by BeginFresh — immediately after its
	// freshness check passes, still inside the one lock that spans the check and the mint
	// — and never otherwise. A test seam only: production never sets it, and nothing here
	// reads it for any other purpose. It exists because the property it proves (the lock
	// is held continuously from the check to the mint) has no other observable moment a
	// black-box test can hook — the gap a two-lock regression would reopen contains no
	// call this store makes at all, clock included.
	afterFreshnessCheck func()
}

// NewStore returns an empty store.
func NewStore() *Store { return NewStoreRemembering(DefaultTTL) }

// NewStoreRemembering is NewStore with the window Minted answers over: the caller names how
// long a minted trace stays claimed (the gateway passes the longest a run grant lives).
func NewStoreRemembering(window time.Duration) *Store {
	if window <= 0 {
		window = DefaultTTL
	}
	return &Store{byTok: map[string]*entry{}, known: map[string]*lineage{},
		minted: map[string]time.Time{}, mintedWindow: window, clock: time.Now}
}

// SetClock replaces the store's clock. A test seam: production never calls it.
func (s *Store) SetClock(now func() time.Time) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.clock = now
}

// Minted reports whether a capability was minted for trace within the
// store's window, live or ended. A caller holding only the standing bearer has no business
// naming such a trace: it would ride the grants the run holds under it.
func (s *Store) Minted(trace string) bool {
	if trace == "" {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	until, ok := s.minted[trace]
	if ok && s.clock().Before(until) {
		return true
	}
	if ok {
		delete(s.minted, trace)
	}
	return false
}

// rememberMintedLocked records a mint. A run grant is tapped at any point in the capability's
// life and lasts the window from THEN, so the trace is remembered until the capability's own
// expiry plus the window — never less than an earlier mint of it. Caller holds s.mu.
func (s *Store) rememberMintedLocked(trace string, expires time.Time) {
	if s.minted == nil {
		s.minted = map[string]time.Time{}
	}
	w := s.mintedWindow
	if w <= 0 {
		w = DefaultTTL
	}
	if until := expires.Add(w); until.After(s.minted[trace]) {
		s.minted[trace] = until
	}
}

func newToken() (string, error) {
	raw := make([]byte, 32)
	if _, err := rand.Read(raw); err != nil {
		return "", fmt.Errorf("minting a capability: %w", err)
	}
	return base64.RawURLEncoding.EncodeToString(raw), nil
}

// Begin mints a capability for trace, ending whatever this trace already held — the resume
// path, where a second /turns/begin for a live trace is not a second turn and must not
// leave two bearers answering for one. Sweeps expired entries first, bounding this store's
// size to roughly what was minted in the last DefaultTTL rather than growing for ever.
//
// A TRUSTED CALLER'S ACT, NEVER A CHILD'S OWN FIRST MINT — that is BeginFresh. THE CALLER
// STATES THE LINEAGE: parentSpanID and depth are the trusted caller's own — read off the
// run row it already holds, the same durable source /turns/begin's parentTrace already
// comes from — so a re-mint names the lineage it always had rather than asking this store
// to remember it. `known`'s own recall is a FALLBACK ONLY, for a caller that sends neither
// (both empty/zero): it does not survive a gateway restart or outlive DefaultTTL, which is
// exactly the gap a subagent parked past either would fall into if this were the only
// source.
func (s *Store) Begin(trace, parentTrace, parentSpanID string, depth int, ttl time.Duration) (
	token string, expiresMs int64, err error) {
	return s.BeginWith(trace, parentTrace, parentSpanID, depth, ttl, Grant{})
}

// BeginWith is Begin with the principal and scope the capability is minted for. A scope already
// recorded for the trace (live, or in its lineage) or for the parent it names is KEPT, and a
// different one is refused with ErrScopeLocked: a re-mint never widens or drops a scope.
func (s *Store) BeginWith(trace, parentTrace, parentSpanID string, depth int, ttl time.Duration,
	g Grant) (token string, expiresMs int64, err error) {
	if trace == "" {
		return "", 0, fmt.Errorf("a capability needs a trace_id")
	}
	if ttl <= 0 {
		ttl = DefaultTTL
	}
	token, err = newToken()
	if err != nil {
		return "", 0, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.sweepLocked()
	g, err = s.bindGrantLocked(trace, parentTrace, g)
	if err != nil {
		return "", 0, err
	}
	// THE ROOT A TRACE WAS FIRST RECORDED WITH SURVIVES A RE-MINT, read before the old
	// capability is dropped: from that live entry, else the lineage record. Only a trace
	// nothing remembers derives one — from its parent's record if the trusted caller names
	// one this store knows, otherwise it is its own root (Begin is the trusted path; only
	// the console and the scheduler reach it).
	root := ""
	for _, e := range s.byTok {
		if e.traceID == trace && e.rootTraceID != "" {
			root = e.rootTraceID
		}
	}
	if l, ok := s.known[trace]; root == "" && ok {
		root = l.rootTraceID
	}
	for tok, e := range s.byTok {
		if e.traceID == trace {
			delete(s.byTok, tok)
		}
	}
	if root == "" {
		if r, _, ok := s.parentOfLocked(parentTrace); ok {
			root = r
		} else {
			root = trace
		}
	}
	if parentSpanID == "" && depth == 0 {
		if l, ok := s.known[trace]; ok {
			parentSpanID, depth = l.parentSpanID, l.depth
		}
	}
	expires := s.clock().Add(ttl)
	s.byTok[token] = &entry{traceID: trace, parentTraceID: parentTrace,
		parentSpanID: parentSpanID, depth: depth, rootTraceID: root, expires: expires, grant: g}
	s.rememberMintedLocked(trace, expires)
	s.known[trace] = &lineage{until: s.clock().Add(max(ttl, DefaultTTL)), parentSpanID: parentSpanID,
		depth: depth, rootTraceID: root, grant: g}
	return token, expires.UnixMilli(), nil
}

// BeginFresh mints a capability for a trace nothing has claimed yet — /turns/child's own
// gate and mint, as ONE LOCKED OPERATION: the "is this trace fresh" check and the write
// that claims it happen under the same lock acquisition, so two concurrent /turns/child
// calls racing the same never-before-seen trace cannot both see "fresh" and both mint.
// fresh is false, and nothing is minted, when the trace is already known — the caller's own
// `policy.HasRunState` check (a different package, its own mutex) still has to be asked
// separately before this is called; that check is not what this lock closes, and cannot
// be, without this package reaching into policy's.
//
// DEPTH IS DERIVED, NEVER TAKEN FROM A CALLER: a root is 0, and a child is its PARENT's own
// recorded depth — looked up here, under this same lock, by parentTrace — plus 1. maxDepth
// is the ceiling on the PARENT's own depth, checked under this same lock before anything is
// minted: a parent already at the ceiling refuses with ErrDepthCeiling rather than minting a
// child one generation further out. maxDepth <= 0 is no valid ceiling and refuses every child:
// policy validation makes it unreachable, and a store handed one anyway fails closed.
func (s *Store) BeginFresh(trace, parentTrace, parentSpanID string, maxDepth int,
	ttl time.Duration) (token string, expiresMs int64, fresh bool, err error) {
	return s.BeginFreshScoped(trace, parentTrace, parentSpanID, maxDepth, ttl, "", nil)
}

// BeginFreshScoped is BeginFresh for a child limited to scope: a non-empty scope replaces the one
// the child would copy from its parent. It is held within the parent's HERE, under the same lock
// as the mint, against the parent's grant as recorded now: within(child, parent) is the policy's
// test, and a parent with a scope that is no longer live, or a nil within, refuses (ErrScopeWider).
// An unscoped parent may be given any scope the caller has checked is defined.
func (s *Store) BeginFreshScoped(trace, parentTrace, parentSpanID string, maxDepth int,
	ttl time.Duration, scope string, within func(child, parent string) bool) (token string, expiresMs int64, fresh bool, err error) {
	if trace == "" {
		return "", 0, false, fmt.Errorf("a capability needs a trace_id")
	}
	if ttl <= 0 {
		ttl = DefaultTTL
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.sweepLocked()
	if s.knownLocked(trace) {
		return "", 0, false, nil
	}
	if s.afterFreshnessCheck != nil {
		s.afterFreshnessCheck()
	}
	// THE PARENT MUST BE ONE THIS STORE KNOWS (live capability, else lineage record): a child
	// that cannot prove a lineage is refused, not made a root of its own — only the console
	// and the scheduler mint roots, and a flood of self-rooted children is the audit table
	// filling again. Nothing is minted.
	parentRoot, parentDepth, parentKnown := s.parentOfLocked(parentTrace)
	if !parentKnown {
		return "", 0, false, ErrUnknownParent
	}
	if scope != "" {
		if !s.liveLocked(parentTrace) {
			return "", 0, false, ErrScopeWider
		}
		if held := s.grantOfLocked(parentTrace).Scope; held != "" && (within == nil || !within(scope, held)) {
			return "", 0, false, ErrScopeWider
		}
	}
	if maxDepth <= 0 || parentDepth >= maxDepth {
		return "", 0, false, ErrDepthCeiling
	}
	token, err = newToken()
	if err != nil {
		return "", 0, false, err
	}
	depth := parentDepth + 1
	expires := s.clock().Add(ttl)
	root := parentRoot
	// THE CHILD ACTS AS ITS PARENT DOES: same principal, same scope, read off the parent's own record.
	// A scope the caller states replaces the parent's: the server has already held it within the
	// parent's, and a trace's scope never changes once minted.
	g := s.grantOfLocked(parentTrace)
	if scope != "" {
		g.Scope = scope
	}
	s.byTok[token] = &entry{traceID: trace, parentTraceID: parentTrace,
		parentSpanID: parentSpanID, depth: depth, rootTraceID: root, expires: expires, grant: g}
	s.rememberMintedLocked(trace, expires)
	s.known[trace] = &lineage{until: s.clock().Add(max(ttl, DefaultTTL)), parentSpanID: parentSpanID,
		depth: depth, rootTraceID: root, grant: g}
	return token, expires.UnixMilli(), true, nil
}

// parentOfLocked is what this store recorded of parentTrace: its root and depth, read from
// its LIVE capability first and only then from the lineage record. The live entry comes
// first because the lineage record lives DefaultTTL while a capability may live longer (the
// scheduler and the relay both ask for more), so a root still running after DefaultTTL has
// no lineage record but still has a capability. ok is false when neither names it. Caller
// holds s.mu.
func (s *Store) parentOfLocked(parentTrace string) (root string, depth int, ok bool) {
	if parentTrace == "" {
		return "", 0, false
	}
	now := s.clock()
	for _, e := range s.byTok {
		if e.traceID == parentTrace && !now.After(e.expires) {
			return e.rootTraceID, e.depth, true
		}
	}
	if l, found := s.known[parentTrace]; found && l.rootTraceID != "" {
		return l.rootTraceID, l.depth, true
	}
	return "", 0, false
}

// Known reports whether a capability has ever been minted for trace within the last
// DefaultTTL — live right now, already ended, or simply swept out of byTok. /turns/child
// (by way of BeginFresh) refuses to mint for a KNOWN trace: the only trace a fresh child
// capability may name is one nothing has claimed yet, which is what keeps a live
// capability from renaming itself onto — and revoking — another trace's own.
func (s *Store) Known(trace string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.knownLocked(trace)
}

// knownLocked is Known's own body, shared with BeginFresh so the check and the mint it
// gates run under the one lock acquisition. Caller holds s.mu.
func (s *Store) knownLocked(trace string) bool {
	if trace == "" {
		return false
	}
	l, ok := s.known[trace]
	if !ok {
		return false
	}
	if !s.clock().Before(l.until) {
		delete(s.known, trace)
		return false
	}
	return true
}

// Check answers whether token is live right now: minted, not expired, and either never
// ended or still inside its grace window. Never cached by a caller — hostd asks it fresh
// on every request, which is what makes a revocation immediate. Returns the entry's own
// parent trace, parent span and depth too, so a caller can bind the lineage a presented
// call claims to the lineage the gateway actually minted this capability under.
func (s *Store) Check(token string, grace time.Duration) (
	traceID, parentTraceID, parentSpanID string, depth int, expiresMs int64, ok bool) {
	c, ok := s.CheckWithRoot(token, grace)
	return c.TraceID, c.ParentTraceID, c.ParentSpanID, c.Depth, c.ExpiresMs, ok
}

// Checked is what one look at a live capability answers: Check's results, plus the original
// task's root (see Root) and the principal it was minted for (see Grant).
type Checked struct {
	TraceID, ParentTraceID, ParentSpanID string
	Depth                                int
	ExpiresMs                            int64
	RootTraceID, Principal               string
	Scope                                string
	Kind, Only                           string
}

// CheckWithRoot is Check with the root and principal read under the same lock, so a request
// that needs all of them takes one trip to the store and cannot see a capability live for one
// answer and gone for the next. The zero Checked, and ok false, for anything Check refuses.
func (s *Store) CheckWithRoot(token string, grace time.Duration) (Checked, bool) {
	if token == "" {
		return Checked{}, false
	}
	if grace <= 0 {
		grace = DefaultGrace
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	e, found := s.byTok[token]
	if !found {
		return Checked{}, false
	}
	now := s.clock()
	if now.After(e.expires) {
		delete(s.byTok, token)
		return Checked{}, false
	}
	if !e.endedAt.IsZero() && now.After(e.endedAt.Add(grace)) {
		delete(s.byTok, token)
		return Checked{}, false
	}
	return Checked{TraceID: e.traceID, ParentTraceID: e.parentTraceID, ParentSpanID: e.parentSpanID,
		Depth: e.depth, ExpiresMs: e.expires.UnixMilli(), RootTraceID: e.rootTraceID,
		Principal: e.grant.Principal, Scope: e.grant.Scope, Kind: e.grant.Kind, Only: e.grant.Only}, true
}

// Root answers the original-task trace of a capability that Check would accept right now,
// under the same liveness rules and grace. ok is false for anything Check refuses, so a
// caller keying by it never keys by a dead or unknown token. Kept beside Check rather than
// widening Check's six results, which a dozen call sites destructure.
func (s *Store) Root(token string, grace time.Duration) (rootTraceID string, ok bool) {
	c, ok := s.CheckWithRoot(token, grace)
	return c.RootTraceID, ok
}

// CheckLive is Check without the grace window: /turns/child's own gate. A capability
// already marked ended is refused here even while Check would still answer OK for it —
// minting a child is new work, and an ended turn does not get to start more of it just
// because a call already in flight is still allowed to land. Returns the capability's own
// recorded depth too, so /turns/child can refuse a presented capability already at the
// depth ceiling before it ever reaches BeginFresh.
func (s *Store) CheckLive(token string) (traceID, parentTraceID string, depth int, ok bool) {
	if token == "" {
		return "", "", 0, false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	e, found := s.byTok[token]
	if !found {
		return "", "", 0, false
	}
	now := s.clock()
	if now.After(e.expires) {
		delete(s.byTok, token)
		return "", "", 0, false
	}
	if !e.endedAt.IsZero() {
		return "", "", 0, false
	}
	return e.traceID, e.parentTraceID, e.depth, true
}

// End marks trace's own live capability ended now, if it has one. Check keeps answering OK
// for the caller's own grace a moment longer. Reports whether there was a live capability
// to end — a trace nothing was minted for, or one already ended, touches nothing.
//
// DOES NOT CASCADE TO CHILDREN. A background task is built to outlive the leg that spawned
// it; ending it the moment its parent's own leg settles would kill a task mid-flight for no
// reason connected to what the task itself is doing. A child's own capability ends when the
// child's OWN run settles — core.subagents wires that — and until then the lineage bound
// into it (Check's own parentTraceID) is what keeps it narrow, not a shared death.
func (s *Store) End(trace string) bool {
	if trace == "" {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, e := range s.byTok {
		if e.traceID == trace && e.endedAt.IsZero() {
			e.endedAt = s.clock()
			return true
		}
	}
	return false
}

// Revoke drops every capability this trace holds at once, with no grace: End leaves the window a call already in flight needs, and a perform
// capability's settle must not (server/parks.go). It reports whether there was one.
func (s *Store) Revoke(trace string) bool {
	if trace == "" {
		return false
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	had := false
	for tok, e := range s.byTok {
		if e.traceID == trace {
			delete(s.byTok, tok)
			had = true
		}
	}
	return had
}

// ParentOf is the parent trace a live capability for `trace` was minted under, "" for a root. ok is false when the trace holds no live
// capability, so a caller that must tell "a root" from "nothing there" can.
func (s *Store) ParentOf(trace string) (parent string, ok bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := s.clock()
	for _, e := range s.byTok {
		if e.traceID == trace && !now.After(e.expires) && e.endedAt.IsZero() && e.grant.Kind != KindPerform {
			return e.parentTraceID, true
		}
	}
	return "", false
}

// HoldsLive reports whether trace has a capability that is neither expired nor ended: a run still going. An ended one answers false even
// inside its grace, because the next mint is new work and the call that was in flight is the old capability's.
func (s *Store) HoldsLive(trace string) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := s.clock()
	for _, e := range s.byTok {
		if e.traceID == trace && !now.After(e.expires) && e.endedAt.IsZero() {
			return true
		}
	}
	return false
}

// LiveKind is HoldsLive that says what the live capability is: Kind "" for a run still going, KindPerform for a capability minted to run a parked call.
// A run's own capability wins when a trace holds both, because that is the one a mint would cut.
func (s *Store) LiveKind(trace string) (kind string, live bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := s.clock()
	for _, e := range s.byTok {
		if e.traceID != trace || now.After(e.expires) || !e.endedAt.IsZero() {
			continue
		}
		if e.grant.Kind != KindPerform {
			return "", true
		}
		kind, live = KindPerform, true
	}
	return kind, live
}

// Live is how many capabilities are outstanding, for tests and for /healthz.
func (s *Store) Live() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.byTok)
}

// sweepLocked drops every capability past its own TTL, ended or not — the bound that keeps
// this store from growing for the gateway's whole lifetime on turns nobody ever asks about
// again. Caller holds s.mu.
func (s *Store) sweepLocked() {
	now := s.clock()
	for tok, e := range s.byTok {
		if now.After(e.expires) {
			delete(s.byTok, tok)
		}
	}
	for trace, l := range s.known {
		if !now.Before(l.until) {
			delete(s.known, trace)
		}
	}
	for trace, until := range s.minted {
		if !now.Before(until) {
			delete(s.minted, trace)
		}
	}
}

// liveLocked reports whether trace holds a turn capability that has not expired. Caller holds s.mu.
func (s *Store) liveLocked(trace string) bool {
	now := s.clock()
	for _, e := range s.byTok {
		if e.traceID == trace && !now.After(e.expires) {
			return true
		}
	}
	return false
}
