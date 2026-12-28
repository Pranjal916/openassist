package ticket

import (
	"errors"
	"testing"
	"time"
)

const (
	startDigest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	startTrace  = "turn-1"
)

// THE PATH IS THE FORM hostd REDEEMS: the turn's trace, the digest, then each name sorted, one per line. hostd's
// binding_path (hostd/routes/roomsecrets.py) and tests/rooms hold the same string.
func TestARoomStartPathIsTheTraceThenTheDigestThenTheSortedNames(t *testing.T) {
	want := startTrace + "\n" + startDigest + "\nalpha\nzeta"
	for _, names := range [][]string{{"zeta", "alpha"}, {"alpha", "zeta"}} {
		if got := RoomStartPath(startTrace, startDigest, names); got != want {
			t.Errorf("RoomStartPath(%v) = %q, want %q", names, got, want)
		}
	}
	if got := RoomStartPath(startTrace, startDigest, nil); got != startTrace+"\n"+startDigest {
		t.Errorf("a start with no secrets binds the trace and the digest alone, got %q", got)
	}
	if RoomStartPath("turn-2", startDigest, nil) == RoomStartPath(startTrace, startDigest, nil) {
		t.Error("two turns' starts write one path")
	}
	in := []string{"zeta", "alpha"}
	RoomStartPath(startTrace, startDigest, in)
	if in[0] != "zeta" {
		t.Error("sorting the names reordered the caller's list")
	}
}

// A ROOM START'S BINDING IS ITS OWN DOMAIN: the same slug, method and path under the connector's
// binding is a different string, so a connector ticket buys no room's secrets.
func TestARoomStartBindingIsNobodyElses(t *testing.T) {
	path := RoomStartPath(startTrace, startDigest, []string{"alpha"})
	// Golden: sha256 of "room-start", a NUL and the path, computed outside Go, so the domain word cannot move unseen.
	const golden = "6154f4c199307f319ce595dc2674ce0768dddd0e6566a4cbac2ed99ea4e66194"
	if got := RoomStartBinding(path); got == Binding(RoomStartSlug, RoomStartMethod, path, "") {
		t.Fatalf("a room start's binding equals another domain's: %s", got)
	}
	if got := RoomStartBinding(path); got != golden {
		t.Errorf("RoomStartBinding = %s, want %s", got, golden)
	}
}

// THE DIGEST AND THE NAME SET ARE WHAT THE TICKET IS FOR, it is spent once, and it ends with its lifetime.
func TestARoomStartTicketIsBoundSpentOnceAndShortLived(t *testing.T) {
	now := time.Unix(1_700_000_000, 0)
	store := NewTicketsWithClock(func() time.Time { return now })
	bound := RoomStartBinding(RoomStartPath(startTrace, startDigest, []string{"alpha", "zeta"}))
	mint := func() string {
		t.Helper()
		id, err := store.MintFor(bound, RoomStartTTL)
		if err != nil {
			t.Fatalf("minting: %v", err)
		}
		return id
	}
	other := "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
	for name, path := range map[string]string{
		"another digest": RoomStartPath(startTrace, other, []string{"alpha", "zeta"}),
		"another turn":   RoomStartPath("turn-2", startDigest, []string{"alpha", "zeta"}),
		"a name added":   RoomStartPath(startTrace, startDigest, []string{"alpha", "beta", "zeta"}),
		"a name dropped": RoomStartPath(startTrace, startDigest, []string{"alpha"}),
		"a name changed": RoomStartPath(startTrace, startDigest, []string{"alpha", "omega"}),
		"no names":       RoomStartPath(startTrace, startDigest, nil),
	} {
		if err := store.Redeem(mint(), RoomStartBinding(path)); !errors.Is(err, ErrTicketNotBound) {
			t.Errorf("%s: redeem gave %v, want ErrTicketNotBound", name, err)
		}
	}

	id := mint()
	if err := store.Redeem(id, bound); err != nil {
		t.Fatalf("the first redemption failed: %v", err)
	}
	if err := store.Redeem(id, bound); !errors.Is(err, ErrNoSuchTicket) {
		t.Errorf("the second redemption gave %v; a start is one decision", err)
	}

	id = mint()
	now = now.Add(RoomStartTTL)
	if err := store.Redeem(id, bound); !errors.Is(err, ErrNoSuchTicket) {
		t.Errorf("a ticket redeemed after %v gave %v", RoomStartTTL, err)
	}
	if RoomStartTTL > time.Minute {
		t.Errorf("RoomStartTTL = %v; the redeem follows the ask at once", RoomStartTTL)
	}
}
