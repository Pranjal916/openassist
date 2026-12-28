package capability

import (
	"errors"
	"openassist/gateway/internal/attacks"
	"testing"
	"time"
)

func TestAGrantIsCopiedByAChildAndAReMint(t *testing.T) {
	s := NewStore()
	tok, _, err := s.BeginWith("root", "", "", 0, time.Minute, Grant{Principal: "svc:web", Scope: "gmail-read"})
	if err != nil {
		t.Fatal(err)
	}
	if g, ok := s.Grant(tok, 0); !ok || g != (Grant{Principal: "svc:web", Scope: "gmail-read"}) {
		t.Fatalf("Grant = %+v %v", g, ok)
	}
	child, _, fresh, err := s.BeginFresh("kid", "root", "span", 2, time.Minute)
	if err != nil || !fresh {
		t.Fatalf("BeginFresh: %v %v", fresh, err)
	}
	if g, _ := s.Grant(child, 0); g.Scope != "gmail-read" || g.Principal != "svc:web" {
		t.Errorf("the child's grant = %+v", g)
	}
	// ENDED, THEN RE-MINTED with nothing asked: the lineage record carries the scope.
	s.End("root")
	again, _, err := s.BeginWith("root", "", "", 0, time.Minute, Grant{Principal: "svc:web"})
	if err != nil {
		t.Fatal(err)
	}
	if g, _ := s.Grant(again, 0); g.Scope != "gmail-read" {
		t.Errorf("a re-mint dropped the scope: %+v", g)
	}
	// Swapping it is refused; a trace nothing recorded takes whatever it asks.
	if _, _, err := s.BeginWith("root", "", "", 0, time.Minute, Grant{Scope: "other"}); !errors.Is(err, ErrScopeLocked) {
		t.Errorf("swapping the scope: %v, want ErrScopeLocked", err)
	}
	if tok, _, err := s.BeginWith("fresh", "", "", 0, time.Minute, Grant{Scope: "other"}); err != nil {
		t.Errorf("a fresh trace asking a scope: %v", err)
	} else if g, _ := s.Grant(tok, 0); g.Scope != "other" {
		t.Errorf("a fresh trace's scope = %+v", g)
	}
	// Plain Begin is unscoped, and a dead token has no grant.
	plain, _, _ := s.Begin("plain", "", "", 0, time.Minute)
	if g, ok := s.Grant(plain, 0); !ok || g != (Grant{}) {
		t.Errorf("Begin's grant = %+v %v, want zero", g, ok)
	}
	if _, ok := s.Grant("nope", 0); ok {
		t.Error("an unknown token has a grant")
	}
}

// A STATED CHILD SCOPE IS HELD WITHIN THE PARENT'S UNDER THE MINT'S OWN LOCK: if the parent expires
// between the caller's liveness check and the mint, a wider scope is still refused, and so is any
// stated scope (the parent is no longer live). Controls: the narrower scope on a live parent, and
// the same wider scope on an unscoped parent, both mint.
func TestAStatedChildScopeIsHeldWithinTheParentsAtTheMint(t *testing.T) {
	within := func(child, parent string) bool { return child == parent || (child == "narrow" && parent == "gmail") }
	now := time.Unix(1_000_000, 0)
	mk := func(scope string) *Store {
		s := NewStore()
		s.SetClock(func() time.Time { return now })
		if _, _, err := s.BeginWith("root", "", "", 0, time.Minute, Grant{Principal: "svc:trusted", Scope: scope}); err != nil {
			t.Fatal(err)
		}
		return s
	}
	live := mk("gmail")
	if _, _, fresh, err := live.BeginFreshScoped("ok", "root", "sp", 2, time.Minute, "narrow", within); err != nil || !fresh {
		t.Errorf("control: a narrower scope on a live parent = %v %v, want minted", fresh, err)
	}
	if _, _, _, err := live.BeginFreshScoped("wide", "root", "sp", 2, time.Minute, "mail-and-cal", within); !errors.Is(err, ErrScopeWider) {
		t.Errorf("a wider scope on a live parent = %v, want ErrScopeWider", err)
	}
	free := mk("")
	if _, _, fresh, err := free.BeginFreshScoped("any", "root", "sp", 2, time.Minute, "mail-and-cal", within); err != nil || !fresh {
		t.Errorf("control: an unscoped parent's stated scope = %v %v, want minted", fresh, err)
	}

	// THE EDGE: the clock passes the parent's expiry after the caller's check, before the mint.
	racy := mk("gmail")
	racy.afterFreshnessCheck = func() { now = now.Add(2 * time.Minute) }
	if tok, _, _, err := racy.BeginFreshScoped("late", "root", "sp", 2, time.Minute, "mail-and-cal", within); !errors.Is(err, ErrScopeWider) || tok != "" {
		t.Errorf("a wider scope minted under a parent that expired in between: %q %v", tok, err)
	}
	if racy.Known("late") {
		t.Errorf("the refused child was remembered")
	}
}

// A PERFORM CAPABILITY CARRIES THE ONE CALL IT MAY MAKE through every place a Grant is built by hand. An empty Only means
// unrestricted, so one copy missed turns the capability into a plain task capability, silently.
func TestStoreGrantCarriesOnly(t *testing.T) {
	s := NewStore()
	tok, _, err := s.BeginWith("task-leg:x", "", "", 0, 120*time.Second,
		Grant{Principal: "task:nightly", Kind: KindPerform, Only: "abc123"})
	if err != nil {
		t.Fatal(err)
	}
	want := Grant{Principal: "task:nightly", Kind: KindPerform, Only: "abc123"}
	if g, ok := s.Grant(tok, 0); !ok || g != want {
		t.Errorf("Store.Grant returned %+v (live=%v), want %+v", g, ok, want)
	}
	if c, ok := s.CheckWithRoot(tok, 0); !ok || c.Kind != KindPerform || c.Only != "abc123" {
		t.Errorf("CheckWithRoot returned kind=%q only=%q", c.Kind, c.Only)
	}
	if g := s.GrantOf("task-leg:x"); g != want {
		t.Errorf("GrantOf returned %+v, want %+v", g, want)
	}
	// What a child copies from its parent's record is the whole grant, so a child of one is confined too (the server refuses the child
	// outright; this is the store failing closed on its own).
	_, _, fresh, err := s.BeginFresh("task-leg:child", "task-leg:x", "span-1", 4, time.Minute)
	if err != nil || !fresh {
		t.Fatalf("minting a child: fresh=%v err=%v", fresh, err)
	}
	if g := s.GrantOf("task-leg:child"); g.Kind != KindPerform || g.Only != "abc123" {
		t.Errorf("a child of a perform capability holds %+v, want it confined to the same call", g)
	}
	// A re-mint of the trace as an ordinary capability is an ordinary one: nothing the earlier grant held is carried into it.
	tok2, _, err := s.BeginWith("task-leg:x", "", "", 0, time.Minute, Grant{Principal: "task:nightly"})
	if err != nil {
		t.Fatal(err)
	}
	if g, _ := s.Grant(tok2, 0); g.Kind != "" || g.Only != "" {
		t.Errorf("an ordinary re-mint holds %+v", g)
	}
	attacks.Check(t, "rt-59", !t.Failed())
}

// A MINT THAT YIELDS A KIND WITH NO CALL, OR A CALL WITH NO KIND, IS AN ERROR: a capability confined to nothing is not a confinement.
func TestAPerformMintWithNoDigestIsAnError(t *testing.T) {
	s := NewStore()
	for _, bad := range []Grant{
		{Principal: "task:nightly", Kind: KindPerform},
		{Principal: "task:nightly", Only: "abc123"},
		{Principal: "task:nightly", Kind: "other", Only: "abc123"},
	} {
		if tok, _, err := s.BeginWith("task-leg:y", "", "", 0, time.Minute, bad); err == nil || tok != "" {
			t.Errorf("minting %+v returned a capability (err=%v)", bad, err)
		}
	}
	if s.Live() != 0 {
		t.Errorf("%d capabilities are live after refused mints", s.Live())
	}
}

// REVOKE HAS NO GRACE, and a trace that is only ended still counts as not live for the next mint.
func TestRevokeDropsACapabilityAtOnceAndEndedIsNotLive(t *testing.T) {
	s := NewStore()
	tok, _, _ := s.BeginWith("t-1", "", "", 0, time.Minute, Grant{Principal: "task:nightly"})
	if !s.HoldsLive("t-1") {
		t.Fatal("a fresh capability is not live")
	}
	s.End("t-1")
	if s.HoldsLive("t-1") {
		t.Error("an ended capability still counts as live for a new mint")
	}
	if _, ok := s.Grant(tok, 5*time.Second); !ok {
		t.Error("End must leave the grace for a call in flight")
	}
	if !s.Revoke("t-1") {
		t.Error("Revoke did not find the capability")
	}
	if _, ok := s.Grant(tok, 5*time.Second); ok {
		t.Error("a revoked capability answers inside its grace")
	}
}

// WHAT IS LIVE ON A TRACE IS SAID, so a refused mint can tell a run still going from a step being run: a run's own capability wins.
func TestLiveKindSaysWhatHoldsTheTrace(t *testing.T) {
	s := NewStore()
	if _, live := s.LiveKind("t-k"); live {
		t.Fatal("a trace nothing was minted for reads live")
	}
	if _, _, err := s.BeginWith("t-k", "", "", 0, time.Minute, Grant{Principal: "task:nightly", Kind: KindPerform, Only: "abc123"}); err != nil {
		t.Fatal(err)
	}
	if kind, live := s.LiveKind("t-k"); !live || kind != KindPerform {
		t.Errorf("a perform capability reads kind=%q live=%v", kind, live)
	}
	s.End("t-k")
	if _, live := s.LiveKind("t-k"); live {
		t.Error("an ended capability still reads live")
	}
	if _, _, err := s.BeginWith("t-r", "", "", 0, time.Minute, Grant{Principal: "task:nightly"}); err != nil {
		t.Fatal(err)
	}
	if kind, live := s.LiveKind("t-r"); !live || kind != "" {
		t.Errorf("a run's own capability reads kind=%q live=%v", kind, live)
	}
}
